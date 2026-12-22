from __future__ import annotations
from calendar import timegm
from datetime import datetime, timezone
import json
import os
import random
import re
import time
from typing import Literal
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo
import feedparser
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

AGENT_IDS = [
    "gemini_allrounder",
    "technical",
    "news_event",
    "momentum",
    "contrarian",
    "sentiment",
    "index",
    "random",
]

AGENT_LABELS = {
    "gemini_allrounder": "Geminiオールラウンダー(検索付)",
    "technical": "テクニカルAI",
    "news_event": "ニュース・イベントAI",
    "momentum": "モメンタムAI",
    "contrarian": "コントラリアンAI",
    "sentiment": "センチメントAI",
    "index": "インデックス(基準)",
    "random": "ランダム(猿)",
}

STYLE_PROFILES = {
    "gemini_allrounder": "【情報制限なし・最新Webニュース付き総合裁量AI】テクニカル・個別ニュース・マクロ速報・モメンタム・逆張り・市場全体の地合い(VIX/ブレッドス)のすべてを統合し、最も勝率とリスクリワードが高い総合判断を行え。",
    "technical": "【純粋テクニカル分析】移動平均の並び(ma_cross)・日足/15分足RSIとその変化(rsi14_chg)・MACD転換(macd_signal/chg)・BB(bb_z)・出来高変化のみから機械的に判断せよ。",
    "news_event": "【ニュース・イベントドリブン】特に[NEW]マーク付きの直近2.5時間以内の新着材料（決算、上方修正、提携、製品、政策等）と初動反応を重視せよ。古いニュースの焼き直しには飛び乗るな。",
    "momentum": "【モメンタム順張り】直近1時間・当日場中・5日・20日の上昇率が高く、出来高増加かつ高値圏(dist_highが0に近い)の強い銘柄に順張りせよ。勢いが失速した保有株は速やかに撤退せよ。",
    "contrarian": "【コントラリアン逆張り】RSIが低く(35以下目安)、25日線乖離・BB・場中急落などで売られすぎ水準にある銘柄の自律反発を狙え。反発して過熱した保有株は利確せよ。",
    "sentiment": "【センチメント・群衆心理】市場全体の熱狂/恐怖度(market_breadth)、出来高急増(vol_ratio)、直近話題の急増(new_2h_count / recent_6h_count)、ヘッドラインの楽観・悲観トーンから資金流入の初動を捉え、過熱ピークや炎上は回避・売却せよ。",
}

SESSION_LABELS = {
    "open": "寄り付き直後（初動チェック）",
    "mid": "場中・毎時セッション（トレンド確認・利確/損切り）",
    "close": "大引け前セッション（引け前の最終調整・持ち越し判断）",
}


class OrderItem(BaseModel):
    action: Literal["BUY", "SELL"] = Field(description="BUY(新規/買い増し) または SELL(全売却)")
    ticker: str = Field(description="対象コード（匿名化されている場合はASSET_XXそのまま）")
    target_weight: float = Field(
        ge=0.0, le=0.30,
        description="BUY時の目標ポートフォリオ比率(0.05〜0.30)。SELL時は0.0",
    )
    stop_loss_pct: float | None = Field(
        default=None, ge=1.0, le=20.0,
        description="BUY時に設定する自動逆指値損切り幅(%、例: 4.0なら買値から-4%で次回までの場中でも自動損切り)。SELL時はnull",
    )
    take_profit_pct: float | None = Field(
        default=None, ge=2.0, le=50.0,
        description="BUY時に設定する自動指値利確幅(%、例: 8.0なら買値から+8%で自動利確)。SELL時はnull",
    )
    reason: str = Field(description="日本語で45文字以内の簡潔な売買理由")


class TradeDecision(BaseModel):
    market_view: str = Field(description="日本語で60文字以内の相場観")
    orders: list[OrderItem] = Field(
        default_factory=list,
        description="実行する注文リスト。明確な優位性がなければ無理に売買せず空リスト(ホールド)にすること",
    )


class LessonItem(BaseModel):
    cause: str = Field(description="損失になった最大の誤算（日本語50文字以内）")
    rule: str = Field(description="自分の投資スタイルを維持したまま次回から守る具体的改善ルール（日本語60文字以内）")


def _pos_qty(pos) -> float:
    return float(pos["qty"]) if isinstance(pos, dict) else float(pos)


def _pos_avg_cost(pos, fallback: float) -> float:
    return float(pos.get("avg_cost", fallback)) if isinstance(pos, dict) else fallback


def _calc_held_hours(buy_date_str: str, market_tz: str) -> float | None:
    if not buy_date_str:
        return None
    tz = ZoneInfo(market_tz)
    now = datetime.now(tz)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(buy_date_str, fmt).replace(tzinfo=tz)
            return max(0.0, round((now - dt).total_seconds() / 3600.0, 1))
        except ValueError:
            continue
    return None


def _sanitize_text_for_anon(text: str, real_to_alias: dict[str, str]) -> str:
    out = text or ""
    for real_t, alias in real_to_alias.items():
        out = out.replace(real_t, alias)
        base = real_t.replace(".T", "")
        if len(base) >= 4:
            out = out.replace(base, alias)
    return out


def _extract_json_block(text: str) -> str:
    s = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.DOTALL)
    if m:
        return m.group(1)
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        return s[start : end + 1]
    return s


def _fetch_macro_news(market: str) -> list[str]:
    """無料Google News RSSからマクロ・市場全体の最新ニュースを取得（API検索課金ゼロ）"""
    if market == "JP":
        queries = ["日経平均 株式", "日銀 為替 ドル円"]
        hl, gl, ceid = "ja", "JP", "JP:ja"
    else:
        queries = ["US stock market S&P 500", "Fed interest rate CPI stock"]
        hl, gl, ceid = "en-US", "US", "US:en"

    now_ts = datetime.now(timezone.utc).timestamp()
    items: list[tuple[float, str]] = []
    seen: set[str] = set()
    for q in queries:
        try:
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}+when:1d&hl={hl}&gl={gl}&ceid={ceid}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as res:
                feed = feedparser.parse(res.read())
            for entry in feed.entries[:6]:
                title = getattr(entry, "title", "").strip()
                if not title or title in seen:
                    continue
                seen.add(title)
                pub_struct = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
                age_h = max(0.0, round((now_ts - timegm(pub_struct)) / 3600.0, 1)) if pub_struct else 12.0
                tag = "NEW " if age_h <= 2.5 else ""
                items.append((age_h, f"[{tag}{age_h}h前] {title}"))
        except Exception:
            pass
    items.sort(key=lambda x: x[0])
    return [text for _, text in items[:8]]


def _portfolio_summary(
    portfolio: dict,
    prices: dict[str, float],
    market_tz: str,
    real_to_alias: dict[str, str] | None = None,
) -> dict:
    nav = portfolio["cash"] + sum(
        _pos_qty(pos) * prices.get(t, 0.0) for t, pos in portfolio["positions"].items()
    )
    holdings = {}
    for t, pos in portfolio["positions"].items():
        if real_to_alias is not None and t not in real_to_alias:
            continue
        key = real_to_alias[t] if real_to_alias is not None else t
        qty = _pos_qty(pos)
        cur_p = prices.get(t, 0.0)
        avg_c = _pos_avg_cost(pos, cur_p)
        val = qty * cur_p
        pnl_pct = ((cur_p / avg_c) - 1) * 100 if avg_c > 0 else 0.0
        buy_reason = pos.get("buy_reason", "") if isinstance(pos, dict) else ""
        if real_to_alias is not None:
            buy_reason = _sanitize_text_for_anon(buy_reason, real_to_alias)
        buy_date = pos.get("buy_date", "") if isinstance(pos, dict) else ""
        item = {
            "weight": round(val / nav, 3) if nav > 0 else 0.0,
            "unrealized_pnl_pct": round(pnl_pct, 2),
            "held_hours": _calc_held_hours(buy_date, market_tz),
            "bought_reason": buy_reason,
        }
        if isinstance(pos, dict):
            if pos.get("stop_loss_pct") is not None:
                item["stop_loss_pct"] = pos["stop_loss_pct"]
            if pos.get("take_profit_pct") is not None:
                item["take_profit_pct"] = pos["take_profit_pct"]
        holdings[key] = item
    return {
        "cash_ratio": round(portfolio["cash"] / nav, 3) if nav > 0 else 1.0,
        "holdings": holdings,
    }


_ACTIVE_MODEL: str | None = None
_SKIP_MODELS: set[str] = set()
_DISCOVERED_MODELS: list[str] | None = None


def _discover_models(client: genai.Client) -> list[str]:
    global _DISCOVERED_MODELS
    if _DISCOVERED_MODELS is not None:
        return _DISCOVERED_MODELS
    found: list[str] = []
    banned = ("embedding", "imagen", "veo", "tts", "audio", "live", "aqa", "robotics", "computer", "image", "learnlm")
    try:
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "")
            methods = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
            if not name.startswith("gemini-"):
                continue
            if any(b in name.lower() for b in banned):
                continue
            if methods and not any("generateContent" in str(x) for x in methods):
                continue
            found.append(name)
        print(f"  -> Discovered API models: {found[:12]}", flush=True)
    except Exception as e:
        print(f"  -> Model list lookup skipped: {str(e)[:120]}", flush=True)
    _DISCOVERED_MODELS = found
    return found


def _candidate_models(client: genai.Client) -> list[str]:
    primary = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    base_models = [
        "gemini-4-hydrogen",
        "gemini-3.1-flash-lite",
        primary,
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
    ]
    discovered = _discover_models(client)
    extra_fast = [m for m in discovered if any(k in m for k in ("lite", "flash", "hydrogen", "helium"))]
    ordered = list(dict.fromkeys(([_ACTIVE_MODEL] if _ACTIVE_MODEL else []) + base_models + extra_fast))
    return [m for m in ordered if m not in _SKIP_MODELS]


def _call_gemini(system_prompt: str, user_payload: dict, schema_cls) -> tuple[BaseModel, str]:
    global _ACTIVE_MODEL
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is empty")
    client = genai.Client(api_key=api_key)
    models = _candidate_models(client)
    prompt = json.dumps(user_payload, ensure_ascii=False)

    last_err = None
    for round_idx in range(2):
        avail = [m for m in models if m not in _SKIP_MODELS]
        if not avail:
            break
        for model_id in avail:
            try:
                resp = client.models.generate_content(
                    model=model_id,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.2,
                        response_mime_type="application/json",
                        response_schema=schema_cls,
                    ),
                )
                _ACTIVE_MODEL = model_id
                print(f"  -> OK ({model_id})", flush=True)
                return schema_cls.model_validate_json(resp.text), model_id
            except Exception as e:
                last_err = e
                msg = str(e)
                print(f"  -> Skip/Retry {model_id}: {msg[:180]}", flush=True)
                if "404" in msg or "NOT_FOUND" in msg or "per day" in msg.lower():
                    _SKIP_MODELS.add(model_id)
                elif "RESOURCE_EXHAUSTED" in msg or "429" in msg:
                    time.sleep(8)
                else:
                    time.sleep(3)
        if round_idx == 0 and any(m not in _SKIP_MODELS for m in models):
            time.sleep(10)
    raise RuntimeError(f"Gemini API call failed: {last_err}")


def _call_gemini_with_optional_search(system_prompt: str, user_payload: dict, schema_cls) -> tuple[BaseModel, str]:
    """無料枠ではRSS検索＋通常API呼び出しを使用。有料枠でENABLE_GEMINI_SEARCH=1指定時のみ公式Search Groundingを有効化"""
    use_official_search = os.getenv("ENABLE_GEMINI_SEARCH", "0").strip() == "1"
    if not use_official_search:
        res, model_id = _call_gemini(system_prompt, user_payload, schema_cls)
        return res, f"{model_id}+rss"

    global _ACTIVE_MODEL
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is empty")
    client = genai.Client(api_key=api_key)
    models = _candidate_models(client)[:3]
    prompt = json.dumps(user_payload, ensure_ascii=False)
    search_tool = types.Tool(google_search=types.GoogleSearch())
    json_guide = (
        "\n\n【出力形式】必ず次のJSONオブジェクトのみを出力せよ（前後の説明文は禁止）:\n"
        '{"market_view":"60文字以内の相場観","orders":[{"action":"BUYまたはSELL","ticker":"銘柄コード",'
        '"target_weight":0.20,"stop_loss_pct":4.0,"take_profit_pct":8.0,"reason":"45文字以内の理由"}]}'
    )

    last_err = None
    for model_id in models:
        try:
            resp = client.models.generate_content(
                model=model_id,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt + json_guide,
                    temperature=0.2,
                    tools=[search_tool],
                ),
            )
            parsed = schema_cls.model_validate_json(_extract_json_block(resp.text))
            _ACTIVE_MODEL = model_id
            print(f"  -> OK ({model_id}+search)", flush=True)
            return parsed, f"{model_id}+search"
        except Exception as e:
            last_err = e
            print(f"  -> Search fallback {model_id}: {str(e)[:160]}", flush=True)
            time.sleep(2)

    print(f"  -> Search grounding unavailable ({str(last_err)[:100]}), using RSS+full-data mode...", flush=True)
    res, model_id = _call_gemini(system_prompt, user_payload, schema_cls)
    return res, f"{model_id}+rss"


def reflect_on_loss(
    agent_id: str,
    market: str,
    loss_trade: dict,
    past_lessons: list[dict],
) -> dict:
    """損失確定トレードを分析し、スタイルを維持したまま改善ルールを生成"""
    style_desc = STYLE_PROFILES[agent_id]
    sys_p = (
        f"あなたは{market}市場の株式投資対決に参戦中のAIトレーダーです。"
        f"あなたの投資スタイルは {style_desc} です。"
        "今回の損失トレードを振り返り、誤算の原因と次回から守る具体的ルールを1つだけ作成せよ。"
        "【厳守】本来の投資スタイル（順張り/逆張り/テクニカル/総合裁量等）は絶対に変更するな。"
        "スタイルを維持したまま、エントリー条件の見極め・逆指値(stop_loss_pct)の設定幅・資金配分(target_weight)の精度だけを高めよ。"
    )
    ticker_display = "ANON_ASSET" if agent_id == "technical" else loss_trade["ticker"]
    payload = {
        "loss_trade": {
            "ticker": ticker_display,
            "buy_date": loss_trade["buy_date"],
            "sell_date": loss_trade["sell_date"],
            "buy_price": loss_trade["buy_price"],
            "sell_price": loss_trade["sell_price"],
            "pnl_pct": loss_trade["pnl_pct"],
            "buy_reason": loss_trade["buy_reason"],
            "sell_reason": loss_trade["sell_reason"],
        },
        "past_rules": [l["rule"] for l in past_lessons[-5:]],
    }
    res, used_model = _call_gemini(sys_p, payload, LessonItem)
    return {
        "date": loss_trade["sell_date"],
        "agent": agent_id,
        "ticker": loss_trade["ticker"],
        "pnl_pct": loss_trade["pnl_pct"],
        "cause": res.cause,
        "rule": res.rule,
        "model": used_model,
    }


def decide_for_agent(
    agent_id: str,
    market: str,
    snapshot: dict,
    news_map: dict[str, dict],
    portfolio: dict,
    rules: dict,
    past_lessons: list[dict] | None = None,
    session: str = "mid",
    day_progress: str = "",
) -> dict:
    stocks = snapshot["stocks"]
    prices = {t: d["price"] for t, d in stocks.items()}
    bench = snapshot["benchmark"]
    if snapshot["benchmark_data"]:
        prices[bench] = snapshot["benchmark_data"].get("price", 0.0)
    market_tz = rules.get("timezone", "Asia/Tokyo" if market == "JP" else "America/New_York")

    if agent_id == "index":
        if bench not in portfolio["positions"]:
            return {
                "market_view": "市場平均インデックスに全額投資して20営業日ホールド。",
                "orders": [{"action": "BUY", "ticker": bench, "target_weight": 0.99, "reason": "初日一括購入"}],
                "model": "rule",
            }
        return {"market_view": "インデックスをそのまま保有継続。", "orders": [], "model": "rule"}

    if agent_id == "random":
        held = list(portfolio["positions"].keys())
        if held and random.random() < 0.75:
            return {"market_view": "ランダム判定：この時間は様子見。", "orders": [], "model": "rule"}
        tickers = list(stocks.keys())
        orders = []
        if len(held) >= 3:
            sell_t = random.choice(held)
            orders.append({"action": "SELL", "ticker": sell_t, "target_weight": 0.0, "reason": "ランダム売却"})
            held.remove(sell_t)
        candidates = [t for t in tickers if t not in held]
        need = max(1, 3 - len(held))
        for buy_t in random.sample(candidates, k=min(need, len(candidates))):
            orders.append({
                "action": "BUY",
                "ticker": buy_t,
                "target_weight": 0.30,
                "stop_loss_pct": 5.0,
                "take_profit_pct": 10.0,
                "reason": "ランダム購入",
            })
        return {"market_view": "ランダムに銘柄を入れ替え。", "orders": orders, "model": "rule"}

    recent_rules = [l["rule"] for l in (past_lessons or [])[-5:]]
    lesson_block = ""
    if recent_rules:
        joined = " / ".join(f"({i+1}) {r}" for i, r in enumerate(recent_rules))
        lesson_block = f" 【過去の損失から得た自分の教訓（必ず意識すること）】{joined}"

    session_desc = SESSION_LABELS.get(session, "場中・毎時セッション")
    progress_note = f"（全{rules.get('max_trading_days', 20)}営業日中 {day_progress}）" if day_progress else ""
    common_rule = (
        f"あなたは20営業日間のリアルタイム株式投資対決({market}市場){progress_note}に参戦中のプロAIトレーダーです。"
        f"現在は【{session_desc}】で、取引時間中は1時間おき（毎時）に相場を確認し、その場の現在値で即時成行売買できます。"
        f"最大保有銘柄数は{rules['max_positions']}銘柄、1銘柄上限比率は{rules['max_weight']}、"
        "売買コストは片道手数料0.1%＋成行スリッページ0.05%です。"
        "【重要・現実的な売買方針】無理に毎時間売買しないでください。明確な優位性がなければordersを空にしてホールド／現金待機せよ。"
        "保有中銘柄には購入理由(bought_reason)と保有時間(held_hours)が表示されるため、"
        "買った直後の些細な値動きで往復ビンタせず、『当初のシナリオが崩れたか・達成されたか』で一貫した売却判断をせよ。"
        "新規BUY時は、場中の急変に備えてリスク管理のため適切な自動損切り幅(stop_loss_pct: 3〜7%目安)と利確目標(take_profit_pct: 6〜15%目安)を設定することを推奨する。"
        f"スタイル:{STYLE_PROFILES[agent_id]}{lesson_block}"
    )

    if agent_id == "gemini_allrounder":
        pf_info = _portfolio_summary(portfolio, prices, market_tz)
        macro_headlines = _fetch_macro_news(market)
        all_stocks = {}
        for t, d in stocks.items():
            ninfo = news_map.get(t, {"new_2h_count": 0, "headlines": []})
            all_stocks[t] = {
                "price": d["price"],
                "intraday_ret": d["intraday_ret"],
                "ret_1h": d["ret_1h"],
                "ret_1d": d["ret_1d"],
                "ret_5d": d["ret_5d"],
                "ret_20d": d["ret_20d"],
                "rsi14": d["rsi14"],
                "rsi14_chg": d["rsi14_chg"],
                "ma_cross": d["ma_cross"],
                "macd_signal": d["macd_signal"],
                "bb_z": d["bb_z"],
                "vol_ratio": d["vol_ratio"],
                "dist_high": d["dist_high"],
                "new_2h_news": ninfo["new_2h_count"],
                "headlines": ninfo["headlines"][:2],
            }
        search_prompt = (
            common_rule
            + f" 対象ユニバース({market}市場の指定30銘柄のみ売買可)と現在の市場環境について、"
            "最新マクロ速報(macro_news)・個別ニュース・テクニカル・モメンタム・逆張り・市場ブレッドスの"
            "すべての情報を統合して最善の売買判断を下せ。"
        )
        payload = {
            "session": session,
            "benchmark": snapshot["benchmark_data"],
            "market_breadth": snapshot.get("market_breadth", {"vix": snapshot["vix"]}),
            "macro_news": macro_headlines,
            "portfolio": pf_info,
            "universe_all_data": all_stocks,
        }
        dec, used_model = _call_gemini_with_optional_search(search_prompt, payload, TradeDecision)
        out = dec.model_dump()
        out["orders"] = [o for o in out["orders"] if o["ticker"] in stocks]
        out["model"] = used_model
        return out

    if agent_id == "technical":
        tickers_sorted = sorted(stocks.keys())
        alias_to_real = {f"ASSET_{i+1:02d}": t for i, t in enumerate(tickers_sorted)}
        real_to_alias = {v: k for k, v in alias_to_real.items()}
        anon_pf = _portfolio_summary(portfolio, prices, market_tz, real_to_alias=real_to_alias)
        filtered = {
            real_to_alias[t]: {
                k: d[k]
                for k in [
                    "intraday_ret", "ret_1h", "ret_1d", "ret_5d",
                    "rsi14", "rsi14_chg", "intra_rsi14",
                    "sma5_diff", "sma25_diff", "sma75_diff", "ma_cross",
                    "macd_hist", "macd_hist_chg", "macd_signal",
                    "bb_z", "vol_ratio",
                ]
            }
            for t, d in stocks.items()
        }
        dec, used_model = _call_gemini(
            common_rule,
            {"session": session, "portfolio": anon_pf, "technical_data": filtered},
            TradeDecision,
        )
        restored = []
        for o in dec.orders:
            real_t = alias_to_real.get(o.ticker.strip())
            if real_t:
                item = o.model_dump()
                item["ticker"] = real_t
                restored.append(item)
        return {"market_view": dec.market_view, "orders": restored, "model": used_model}

    pf_info = _portfolio_summary(portfolio, prices, market_tz)

    if agent_id == "news_event":
        news_items = [
            (t, news_map[t]) for t in stocks if t in news_map and news_map[t].get("headlines")
        ]
        news_items.sort(key=lambda x: (x[1]["new_2h_count"], x[1]["recent_6h_count"]), reverse=True)
        filtered = {
            t: {
                "intraday_ret": stocks[t]["intraday_ret"],
                "ret_1h": stocks[t]["ret_1h"],
                "new_2h_count": info["new_2h_count"],
                "headlines": info["headlines"],
            }
            for t, info in news_items
        }
        dec, used_model = _call_gemini(
            common_rule,
            {"session": session, "portfolio": pf_info, "news": filtered},
            TradeDecision,
        )
        out = dec.model_dump()
        out["model"] = used_model
        return out

    if agent_id == "momentum":
        ranked = sorted(stocks.items(), key=lambda x: x[1]["ret_5d"], reverse=True)
        filtered = {
            t: {k: d[k] for k in ["intraday_ret", "ret_1h", "ret_1d", "ret_5d", "ret_20d", "vol_ratio", "dist_high"]}
            for t, d in ranked
        }
        dec, used_model = _call_gemini(
            common_rule,
            {"session": session, "portfolio": pf_info, "momentum_ranking": filtered},
            TradeDecision,
        )
        out = dec.model_dump()
        out["model"] = used_model
        return out

    if agent_id == "contrarian":
        ranked = sorted(stocks.items(), key=lambda x: x[1]["rsi14"])
        filtered = {
            t: {k: d[k] for k in ["intraday_ret", "ret_1h", "ret_1d", "ret_5d", "ret_20d", "rsi14", "rsi14_chg", "sma25_diff", "bb_z"]}
            for t, d in ranked
        }
        dec, used_model = _call_gemini(
            common_rule,
            {"session": session, "vix": snapshot["vix"], "portfolio": pf_info, "oversold_ranking": filtered},
            TradeDecision,
        )
        out = dec.model_dump()
        out["model"] = used_model
        return out

    if agent_id == "sentiment":
        buzz = []
        for t, d in stocks.items():
            ninfo = news_map.get(t, {"new_2h_count": 0, "recent_6h_count": 0, "total_count": 0, "headlines": []})
            score = ninfo["new_2h_count"] * 3 + ninfo["recent_6h_count"] + d["vol_ratio"]
            buzz.append((score, t, d, ninfo))
        buzz.sort(key=lambda x: x[0], reverse=True)
        filtered = {
            t: {
                "new_2h_count": ninfo["new_2h_count"],
                "recent_6h_count": ninfo["recent_6h_count"],
                "total_48h_count": ninfo["total_count"],
                "vol_ratio": d["vol_ratio"],
                "intraday_ret": d["intraday_ret"],
                "ret_1h": d["ret_1h"],
                "headlines": ninfo["headlines"][:3],
            }
            for _, t, d, ninfo in buzz[:20]
        }
        dec, used_model = _call_gemini(
            common_rule,
            {
                "session": session,
                "market_breadth": snapshot.get("market_breadth", {"vix": snapshot["vix"]}),
                "portfolio": pf_info,
                "buzz_sentiment": filtered,
            },
            TradeDecision,
        )
        out = dec.model_dump()
        out["model"] = used_model
        return out

    raise ValueError(f"Unknown agent_id: {agent_id}")

from __future__ import annotations
import json
import os
import random
import time
from typing import Literal
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

AGENT_IDS = [
    "technical",
    "news_event",
    "momentum",
    "contrarian",
    "sentiment",
    "index",
    "random",
]

AGENT_LABELS = {
    "technical": "テクニカルAI",
    "news_event": "ニュース・イベントAI",
    "momentum": "モメンタムAI",
    "contrarian": "コントラリアンAI",
    "sentiment": "センチメントAI",
    "index": "インデックス(基準)",
    "random": "ランダム(猿)",
}

STYLE_PROFILES = {
    "technical": "【純粋テクニカル分析】移動平均の並び・RSI・MACD・ボリンジャーバンド(bb_z)・出来高変化・直近1時間の値動きのみから機械的に売買判断せよ。",
    "news_event": "【ニュース・イベントドリブン】決算、上方修正、提携、新製品、政策ニュース等の材料インパクトと市場の初動反応を重視して売買判断せよ。",
    "momentum": "【モメンタム順張り】直近1時間・当日場中・5日・20日の上昇率が高く、出来高増加かつ高値圏(dist_highが0に近い)の強い銘柄に順張りせよ。勢いが失速した保有株は速やかに撤退せよ。",
    "contrarian": "【コントラリアン逆張り】RSIが低く(35以下目安)、25日線乖離・BB・場中急落などで売られすぎ水準にある銘柄の自律反発を狙え。反発して過熱した保有株は利確せよ。",
    "sentiment": "【センチメント・群衆心理】話題量(mention_count)とヘッドラインの熱狂・楽観・悲観トーンを読み取り、資金が向かい始めた話題株を先回り買いし、過熱ピークやネガティブ炎上は回避・売却せよ。",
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
    reason: str = Field(description="日本語で40文字以内の簡潔な売買理由")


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


def _portfolio_summary(portfolio: dict, prices: dict[str, float]) -> dict:
    nav = portfolio["cash"] + sum(
        _pos_qty(pos) * prices.get(t, 0.0) for t, pos in portfolio["positions"].items()
    )
    holdings = {}
    for t, pos in portfolio["positions"].items():
        qty = _pos_qty(pos)
        cur_p = prices.get(t, 0.0)
        avg_c = _pos_avg_cost(pos, cur_p)
        val = qty * cur_p
        pnl_pct = ((cur_p / avg_c) - 1) * 100 if avg_c > 0 else 0.0
        holdings[t] = {
            "weight": round(val / nav, 3) if nav > 0 else 0.0,
            "unrealized_pnl_pct": round(pnl_pct, 2),
        }
    return {
        "cash_ratio": round(portfolio["cash"] / nav, 3) if nav > 0 else 1.0,
        "holdings": holdings,
    }


_ACTIVE_MODEL: str | None = None
_SKIP_MODELS: set[str] = set()


def _call_gemini(system_prompt: str, user_payload: dict, schema_cls):
    global _ACTIVE_MODEL
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    primary = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    # 1時間おき（最大65〜75回/日）でも無料枠内で安定稼働するよう複数モデルへ自動分散・切替
    base_models = [
        "gemini-4-hydrogen",
        "gemini-3.1-flash-lite",
        primary,
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
    ]
    ordered = list(dict.fromkeys(([_ACTIVE_MODEL] if _ACTIVE_MODEL else []) + base_models))
    models = [m for m in ordered if m not in _SKIP_MODELS]
    prompt = json.dumps(user_payload, ensure_ascii=False)

    last_err = None
    for round_idx in range(2):
        for model_id in list(models):
            if model_id in _SKIP_MODELS:
                continue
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
                return schema_cls.model_validate_json(resp.text)
            except Exception as e:
                last_err = e
                msg = str(e)
                print(f"  -> Skip/Retry {model_id}: {msg[:160]}", flush=True)
                if "404" in msg or "per day" in msg or "RESOURCE_EXHAUSTED" in msg:
                    _SKIP_MODELS.add(model_id)
                else:
                    time.sleep(3)
        if round_idx == 0 and any(m not in _SKIP_MODELS for m in models):
            time.sleep(8)
    raise RuntimeError(f"Gemini API call failed: {last_err}")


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
        "【厳守】本来の投資スタイル（順張り/逆張り/テクニカル等）は絶対に変更するな。"
        "スタイルを維持したまま、エントリー条件の見極め・損切りタイミング・資金配分(target_weight)の精度だけを高めよ。"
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
    res: LessonItem = _call_gemini(sys_p, payload, LessonItem)
    return {
        "date": loss_trade["sell_date"],
        "agent": agent_id,
        "ticker": loss_trade["ticker"],
        "pnl_pct": loss_trade["pnl_pct"],
        "cause": res.cause,
        "rule": res.rule,
    }


def decide_for_agent(
    agent_id: str,
    market: str,
    snapshot: dict,
    news_map: dict[str, list[str]],
    portfolio: dict,
    rules: dict,
    past_lessons: list[dict] | None = None,
    session: str = "mid",
) -> dict:
    stocks = snapshot["stocks"]
    prices = {t: d["price"] for t, d in stocks.items()}
    bench = snapshot["benchmark"]
    if snapshot["benchmark_data"]:
        prices[bench] = snapshot["benchmark_data"].get("price", 0.0)

    if agent_id == "index":
        if bench not in portfolio["positions"]:
            return {
                "market_view": "市場平均インデックスに全額投資して1ヶ月間ホールド。",
                "orders": [{"action": "BUY", "ticker": bench, "target_weight": 0.99, "reason": "初日一括購入"}],
            }
        return {"market_view": "インデックスをそのまま保有継続。", "orders": []}

    if agent_id == "random":
        # 1時間おき（1日6〜7回）のため、各回25%の確率で動く自然な頻度に設定
        held = list(portfolio["positions"].keys())
        if held and random.random() < 0.75:
            return {"market_view": "ランダム判定：この時間は様子見。", "orders": []}
        tickers = list(stocks.keys())
        orders = []
        if len(held) >= 3:
            sell_t = random.choice(held)
            orders.append({"action": "SELL", "ticker": sell_t, "target_weight": 0.0, "reason": "ランダム売却"})
            held.remove(sell_t)
        candidates = [t for t in tickers if t not in held]
        need = max(1, 3 - len(held))
        for buy_t in random.sample(candidates, k=min(need, len(candidates))):
            orders.append({"action": "BUY", "ticker": buy_t, "target_weight": 0.30, "reason": "ランダム購入"})
        return {"market_view": "ランダムに銘柄を入れ替え。", "orders": orders}

    recent_rules = [l["rule"] for l in (past_lessons or [])[-5:]]
    lesson_block = ""
    if recent_rules:
        joined = " / ".join(f"({i+1}) {r}" for i, r in enumerate(recent_rules))
        lesson_block = f" 【過去の損失から得た自分の教訓（必ず意識すること）】{joined}"

    session_desc = SESSION_LABELS.get(session, "場中・毎時セッション")
    common_rule = (
        f"あなたは1ヶ月間のリアルタイム株式投資対決({market}市場)に参戦中のプロAIトレーダーです。"
        f"現在は【{session_desc}】で、取引時間中は1時間おき（毎時）に相場を確認し、その場の現在値で即時成行売買できます。"
        f"最大保有銘柄数は{rules['max_positions']}銘柄、1銘柄上限比率は{rules['max_weight']}、売買手数料は片道0.1%です。"
        "【重要・現実的な売買方針】無理に毎時間売買する必要はありません。"
        "1時間ごとに常に取引機会があるため、自分のスタイルに合致する明確なエントリー機会・利確・損切りタイミングが来た時だけ注文し、"
        "優位性が見当たらない時はためらわず『何もしない（ordersを空にしてホールド／現金待機）』を選んでください。"
        "保有中銘柄の含み損益(unrealized_pnl_pct)と場中の値動き(intraday_ret, ret_1h)も踏まえて判断してください。"
        f"スタイル:{STYLE_PROFILES[agent_id]}{lesson_block}"
    )
    pf_info = _portfolio_summary(portfolio, prices)

    if agent_id == "technical":
        tickers_sorted = sorted(stocks.keys())
        alias_to_real = {f"ASSET_{i+1:02d}": t for i, t in enumerate(tickers_sorted)}
        real_to_alias = {v: k for k, v in alias_to_real.items()}
        anon_pf = {
            "cash_ratio": pf_info["cash_ratio"],
            "holdings": {real_to_alias[t]: v for t, v in pf_info["holdings"].items() if t in real_to_alias},
        }
        filtered = {
            real_to_alias[t]: {
                k: d[k]
                for k in ["intraday_ret", "ret_1h", "ret_1d", "ret_5d", "rsi14", "sma5_diff", "sma25_diff", "sma75_diff", "macd_hist", "bb_z", "vol_ratio"]
            }
            for t, d in stocks.items()
        }
        dec: TradeDecision = _call_gemini(common_rule, {"session": session, "portfolio": anon_pf, "technical_data": filtered}, TradeDecision)
        restored = []
        for o in dec.orders:
            real_t = alias_to_real.get(o.ticker.strip())
            if real_t:
                item = o.model_dump()
                item["ticker"] = real_t
                restored.append(item)
        return {"market_view": dec.market_view, "orders": restored}

    if agent_id == "news_event":
        filtered = {
            t: {"intraday_ret": stocks[t]["intraday_ret"], "ret_1d": stocks[t]["ret_1d"], "headlines": news_map.get(t, [])}
            for t in stocks if news_map.get(t)
        }
        dec = _call_gemini(common_rule, {"session": session, "portfolio": pf_info, "news": filtered}, TradeDecision)
        return dec.model_dump()

    if agent_id == "momentum":
        ranked = sorted(stocks.items(), key=lambda x: x[1]["ret_5d"], reverse=True)
        filtered = {
            t: {k: d[k] for k in ["intraday_ret", "ret_1h", "ret_1d", "ret_5d", "ret_20d", "vol_ratio", "dist_high"]}
            for t, d in ranked
        }
        dec = _call_gemini(common_rule, {"session": session, "portfolio": pf_info, "momentum_ranking": filtered}, TradeDecision)
        return dec.model_dump()

    if agent_id == "contrarian":
        ranked = sorted(stocks.items(), key=lambda x: x[1]["rsi14"])
        filtered = {
            t: {k: d[k] for k in ["intraday_ret", "ret_1h", "ret_1d", "ret_5d", "ret_20d", "rsi14", "sma25_diff", "bb_z"]}
            for t, d in ranked
        }
        dec = _call_gemini(common_rule, {"session": session, "vix": snapshot["vix"], "portfolio": pf_info, "oversold_ranking": filtered}, TradeDecision)
        return dec.model_dump()

    if agent_id == "sentiment":
        buzz = sorted(
            [(t, len(h), h) for t, h in news_map.items() if t in stocks],
            key=lambda x: x[1],
            reverse=True,
        )
        filtered = {t: {"mention_count": c, "intraday_ret": stocks[t]["intraday_ret"], "headlines": h} for t, c, h in buzz}
        dec = _call_gemini(common_rule, {"session": session, "vix": snapshot["vix"], "portfolio": pf_info, "buzz_sentiment": filtered}, TradeDecision)
        return dec.model_dump()

    raise ValueError(f"Unknown agent_id: {agent_id}")

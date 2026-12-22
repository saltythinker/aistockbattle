from __future__ import annotations
import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from src.agents import AGENT_IDS

TRADE_FIELDS = [
    "date", "agent", "action", "ticker", "qty", "price", "pnl_pct", "reason", "market_view", "model",
]


def _data_dir(market: str) -> Path:
    p = Path("data") / market
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pos_qty(pos) -> float:
    return float(pos["qty"]) if isinstance(pos, dict) else float(pos)


def _pos_avg_cost(pos, fallback: float) -> float:
    return float(pos.get("avg_cost", fallback)) if isinstance(pos, dict) else fallback


def _fresh_state(rules: dict) -> dict:
    return {
        "start_date": rules.get("start_date", "2026-12-22"),
        "max_trading_days": int(rules.get("max_trading_days", 20)),
        "completed": False,
        "last_executed_date": None,
        "last_session_id": None,
        "last_checked_utc": None,
        "trading_days": 0,
        "last_prices": {},
        "portfolios": {
            aid: {
                "cash": rules["initial_cash"],
                "positions": {},
                "total_fees": 0.0,
                "last_market_view": "",
                "last_model": "",
            }
            for aid in AGENT_IDS
        },
    }


def reset_all_data(all_rules: dict) -> None:
    """日米すべての過去データ（口座・履歴・売買ログ・反省ノート）を初期化"""
    for market in ("JP", "US"):
        mdir = Path("data") / market
        if mdir.exists():
            shutil.rmtree(mdir)
        mdir.mkdir(parents=True, exist_ok=True)
        rules = all_rules[market]
        save_state(market, _fresh_state(rules))
        save_lessons(market, {aid: [] for aid in AGENT_IDS})
    print("[reset] All JP & US battle data reset to Day 0 / 20 trading days.", flush=True)


def load_state(market: str, rules: dict) -> dict:
    path = _data_dir(market) / "state.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("start_date", rules.get("start_date", "2026-12-22"))
        data.setdefault("max_trading_days", int(rules.get("max_trading_days", 20)))
        data.setdefault("completed", False)
        data.setdefault("last_session_id", None)
        data.setdefault("last_checked_utc", None)
        data.setdefault("last_prices", {})
        for aid in AGENT_IDS:
            pf = data.setdefault("portfolios", {}).setdefault(
                aid, {"cash": rules["initial_cash"], "positions": {}}
            )
            pf.setdefault("total_fees", 0.0)
            pf.setdefault("last_market_view", "")
            pf.setdefault("last_model", "")
        return data
    return _fresh_state(rules)


def save_state(market: str, state: dict) -> None:
    (_data_dir(market) / "state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_lessons(market: str) -> dict[str, list[dict]]:
    path = _data_dir(market) / "lessons.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        for aid in AGENT_IDS:
            data.setdefault(aid, [])
        return data
    return {aid: [] for aid in AGENT_IDS}


def save_lessons(market: str, lessons: dict[str, list[dict]]) -> None:
    (_data_dir(market) / "lessons.json").write_text(
        json.dumps(lessons, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _append_trades_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            existing_fields = reader.fieldnames or []
            if existing_fields != TRADE_FIELDS:
                old_rows = [{k: r.get(k, "") for k in TRADE_FIELDS} for r in reader]
                with path.open("w", newline="", encoding="utf-8") as wf:
                    w = csv.DictWriter(wf, fieldnames=TRADE_FIELDS)
                    w.writeheader()
                    w.writerows(old_rows)
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
        if not exists:
            w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in TRADE_FIELDS})


def _parse_local_to_utc(stamp_str: str, market_tz: str) -> datetime | None:
    if not stamp_str:
        return None
    tz = ZoneInfo(market_tz)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(stamp_str, fmt).replace(tzinfo=tz).astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def trigger_auto_sl_tp(
    market: str,
    state: dict,
    snapshot: dict,
    rules: dict,
) -> tuple[list[dict], list[dict]]:
    """前回チェック以降の15分足高値/安値で逆指値(SL)・指値(TP)がヒットしていれば自動約定"""
    market_tz = rules.get("timezone", "Asia/Tokyo" if market == "JP" else "America/New_York")
    now_local = datetime.now(ZoneInfo(market_tz))
    stamp = now_local.strftime("%Y-%m-%d %H:%M")

    fee_rate = rules.get("fee_rate", 0.001)
    slip_rate = rules.get("slippage_rate", 0.0005)
    intra_bars = snapshot.get("intra_bars", {})
    cur_prices = {t: d["price"] for t, d in snapshot["stocks"].items()}
    cur_prices[snapshot["benchmark"]] = snapshot["benchmark_data"].get("price", 0.0)

    last_checked_utc = None
    if state.get("last_checked_utc"):
        try:
            last_checked_utc = datetime.fromisoformat(state["last_checked_utc"])
        except ValueError:
            last_checked_utc = None

    auto_trades: list[dict] = []
    auto_losses: list[dict] = []

    for aid in AGENT_IDS:
        if aid == "index":
            continue
        pf = state["portfolios"][aid]
        for t in list(pf["positions"].keys()):
            pos = pf["positions"][t]
            if not isinstance(pos, dict):
                continue
            sl_price = pos.get("stop_loss_price")
            tp_price = pos.get("take_profit_price")
            if not sl_price and not tp_price:
                continue

            qty = _pos_qty(pos)
            avg_cost = _pos_avg_cost(pos, cur_prices.get(t, 0.0))
            if qty <= 0:
                continue

            buy_utc = _parse_local_to_utc(pos.get("buy_date", ""), market_tz)
            cutoff_utc = max(x for x in [buy_utc, last_checked_utc] if x is not None) if (buy_utc or last_checked_utc) else None

            bars = intra_bars.get(t, [])
            relevant_bars = []
            for b in bars:
                try:
                    bts = datetime.fromisoformat(b["ts_utc"])
                except ValueError:
                    continue
                if cutoff_utc is None or bts > cutoff_utc:
                    relevant_bars.append(b)
            if not relevant_bars and cur_prices.get(t, 0.0) > 0:
                p = cur_prices[t]
                relevant_bars = [{"open": p, "high": p, "low": p, "close": p}]

            hit_type = None
            exec_price = 0.0
            for b in relevant_bars:
                hit_sl = bool(sl_price and b["low"] <= sl_price)
                hit_tp = bool(tp_price and b["high"] >= tp_price)
                if hit_sl:
                    base_p = min(float(sl_price), float(b["open"])) if b["open"] < sl_price else float(sl_price)
                    exec_price = round(base_p * (1 - slip_rate), 2)
                    hit_type = "SL"
                    break
                if hit_tp:
                    exec_price = round(max(float(tp_price), float(b["open"])) if b["open"] > tp_price else float(tp_price), 2)
                    hit_type = "TP"
                    break

            if not hit_type or exec_price <= 0:
                continue

            gross = qty * exec_price
            fee_cost = gross * fee_rate
            proceeds = gross - fee_cost
            cost_basis = qty * avg_cost * (1 + fee_rate)
            pnl_pct = round(((proceeds / cost_basis) - 1) * 100, 2) if cost_basis > 0 else 0.0

            pf["cash"] += proceeds
            pf["total_fees"] = round(pf.get("total_fees", 0.0) + fee_cost, 2)
            buy_reason = pos.get("buy_reason", "")
            buy_date = pos.get("buy_date", "")
            del pf["positions"][t]

            if hit_type == "SL":
                reason = f"[自動逆指値損切り] -{pos.get('stop_loss_pct')}%ライン到達"
                model_tag = "auto_sl"
            else:
                reason = f"[自動指値利確] +{pos.get('take_profit_pct')}%ライン到達"
                model_tag = "auto_tp"

            auto_trades.append({
                "date": stamp, "agent": aid, "action": "SELL", "ticker": t,
                "qty": round(qty, 4), "price": exec_price, "pnl_pct": pnl_pct,
                "reason": reason, "market_view": "場中トリガー自動約定", "model": model_tag,
            })
            if pnl_pct < 0 and aid not in ("index", "random"):
                auto_losses.append({
                    "agent": aid, "ticker": t, "buy_date": buy_date, "sell_date": stamp,
                    "buy_price": avg_cost, "sell_price": exec_price, "pnl_pct": pnl_pct,
                    "buy_reason": buy_reason, "sell_reason": reason,
                })

    if auto_trades:
        print(f"[{market}] Auto SL/TP triggered: {len(auto_trades)} order(s)", flush=True)
    return auto_trades, auto_losses


def record_valuation(market: str, state: dict, snapshot: dict, rules: dict, stamp: str) -> list[dict]:
    prices = {t: d["price"] for t, d in snapshot["stocks"].items()}
    prices[snapshot["benchmark"]] = snapshot["benchmark_data"].get("price", 0.0)

    hist_path = _data_dir(market) / "history.csv"
    existing_rows = []
    if hist_path.exists():
        with hist_path.open("r", encoding="utf-8") as f:
            existing_rows = [r for r in csv.DictReader(f) if r["date"] != stamp]

    new_rows = []
    for aid, pf in state["portfolios"].items():
        nav = pf["cash"] + sum(_pos_qty(pos) * prices.get(t, 0.0) for t, pos in pf["positions"].items())
        ret_pct = (nav / rules["initial_cash"] - 1) * 100
        new_rows.append({
            "date": stamp,
            "agent": aid,
            "nav": round(nav, 2),
            "return_pct": round(ret_pct, 2),
            "cash": round(pf["cash"], 2),
            "positions_count": len(pf["positions"]),
        })

    all_rows = existing_rows + new_rows
    with hist_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["date", "agent", "nav", "return_pct", "cash", "positions_count"])
        w.writeheader()
        w.writerows(all_rows)

    return sorted(new_rows, key=lambda x: x["return_pct"], reverse=True)


def execute_live_decisions(
    market: str,
    state: dict,
    snapshot: dict,
    rules: dict,
    decisions: dict,
    session: str,
    pre_trades: list[dict] | None = None,
    pre_losses: list[dict] | None = None,
) -> dict:
    market_tz = rules.get("timezone", "Asia/Tokyo" if market == "JP" else "America/New_York")
    now_local = datetime.now(ZoneInfo(market_tz))
    today_local = str(now_local.date())
    stamp = now_local.strftime("%Y-%m-%d %H:%M")

    cur_prices = {t: d["price"] for t, d in snapshot["stocks"].items()}
    cur_prices[snapshot["benchmark"]] = snapshot["benchmark_data"].get("price", 0.0)

    fee_rate = rules.get("fee_rate", 0.001)
    slip_rate = rules.get("slippage_rate", 0.0005)
    trade_rows: list[dict] = list(pre_trades or [])
    loss_trades: list[dict] = list(pre_losses or [])

    for aid in AGENT_IDS:
        pf = state["portfolios"][aid]
        dec = decisions.get(aid, {})
        orders = dec.get("orders", [])
        used_model = dec.get("model", "")
        if dec.get("market_view"):
            pf["last_market_view"] = dec["market_view"]
        if used_model:
            pf["last_model"] = used_model

        for o in [x for x in orders if x.get("action") == "SELL"]:
            t = o.get("ticker")
            pos = pf["positions"].get(t)
            qty = _pos_qty(pos) if pos else 0.0
            raw_price = cur_prices.get(t, 0.0)
            if qty > 0 and raw_price > 0:
                exec_price = round(raw_price * (1 - slip_rate), 2)
                avg_cost = _pos_avg_cost(pos, exec_price)
                buy_reason = pos.get("buy_reason", "") if isinstance(pos, dict) else ""
                buy_date = pos.get("buy_date", "") if isinstance(pos, dict) else ""

                gross = qty * exec_price
                fee_cost = gross * fee_rate
                slip_cost = qty * (raw_price - exec_price)
                proceeds = gross - fee_cost
                cost_basis = qty * avg_cost * (1 + fee_rate)
                pnl_pct = round(((proceeds / cost_basis) - 1) * 100, 2) if cost_basis > 0 else 0.0

                pf["cash"] += proceeds
                pf["total_fees"] = round(pf.get("total_fees", 0.0) + fee_cost + slip_cost, 2)
                del pf["positions"][t]
                trade_rows.append({
                    "date": stamp, "agent": aid, "action": "SELL", "ticker": t,
                    "qty": round(qty, 4), "price": exec_price, "pnl_pct": pnl_pct,
                    "reason": o.get("reason", ""), "market_view": dec.get("market_view", ""),
                    "model": used_model,
                })
                if pnl_pct < 0 and aid not in ("index", "random"):
                    loss_trades.append({
                        "agent": aid, "ticker": t, "buy_date": buy_date, "sell_date": stamp,
                        "buy_price": avg_cost, "sell_price": exec_price, "pnl_pct": pnl_pct,
                        "buy_reason": buy_reason, "sell_reason": o.get("reason", ""),
                    })

        nav = pf["cash"] + sum(_pos_qty(p) * cur_prices.get(t, 0.0) for t, p in pf["positions"].items())
        for o in [x for x in orders if x.get("action") == "BUY"]:
            t = o.get("ticker")
            raw_price = cur_prices.get(t, 0.0)
            if not t or raw_price <= 0:
                continue
            if t not in pf["positions"] and len(pf["positions"]) >= rules["max_positions"]:
                continue

            exec_price = round(raw_price * (1 + slip_rate), 2)
            max_w = 0.99 if aid == "index" else rules["max_weight"]
            target_w = min(max(float(o.get("target_weight", 0.0)), 0.0), max_w)
            old_pos = pf["positions"].get(t)
            old_qty = _pos_qty(old_pos) if old_pos else 0.0
            old_avg = _pos_avg_cost(old_pos, exec_price) if old_pos else exec_price

            buy_budget = min(nav * target_w - old_qty * exec_price, pf["cash"] / (1 + fee_rate))
            if buy_budget <= exec_price * (0.01 if rules["fractional"] else 1.0):
                continue

            qty = round(buy_budget / exec_price, 4) if rules["fractional"] else int(buy_budget // exec_price)
            if qty <= 0:
                continue
            gross = qty * exec_price
            fee_cost = gross * fee_rate
            slip_cost = qty * (exec_price - raw_price)
            cost = gross + fee_cost
            if cost > pf["cash"]:
                continue

            new_qty = round(old_qty + qty, 4)
            new_avg = round((old_qty * old_avg + qty * exec_price) / new_qty, 2)
            pf["cash"] -= cost
            pf["total_fees"] = round(pf.get("total_fees", 0.0) + fee_cost + slip_cost, 2)

            sl_pct = o.get("stop_loss_pct")
            tp_pct = o.get("take_profit_pct")
            if sl_pct is None and isinstance(old_pos, dict):
                sl_pct = old_pos.get("stop_loss_pct")
            if tp_pct is None and isinstance(old_pos, dict):
                tp_pct = old_pos.get("take_profit_pct")

            pos_obj = {
                "qty": new_qty,
                "avg_cost": new_avg,
                "buy_date": old_pos.get("buy_date", stamp) if isinstance(old_pos, dict) else stamp,
                "buy_reason": o.get("reason", ""),
            }
            if sl_pct is not None and aid != "index":
                pos_obj["stop_loss_pct"] = round(float(sl_pct), 2)
                pos_obj["stop_loss_price"] = round(new_avg * (1 - float(sl_pct) / 100.0), 2)
            if tp_pct is not None and aid != "index":
                pos_obj["take_profit_pct"] = round(float(tp_pct), 2)
                pos_obj["take_profit_price"] = round(new_avg * (1 + float(tp_pct) / 100.0), 2)

            pf["positions"][t] = pos_obj
            trade_rows.append({
                "date": stamp, "agent": aid, "action": "BUY", "ticker": t,
                "qty": qty, "price": exec_price, "pnl_pct": "",
                "reason": o.get("reason", ""), "market_view": dec.get("market_view", ""),
                "model": used_model,
            })

    if state["last_executed_date"] != today_local:
        state["trading_days"] += 1
    state["last_executed_date"] = today_local
    state["last_session_id"] = f"{today_local}_{session}"
    state["last_checked_utc"] = snapshot.get("fetched_utc") or datetime.now(timezone.utc).isoformat()
    state["last_prices"] = cur_prices

    max_days = int(rules.get("max_trading_days", 20))
    just_completed = False
    if state["trading_days"] >= max_days and session == "close":
        state["completed"] = True
        just_completed = True

    save_state(market, state)

    _append_trades_csv(_data_dir(market) / "trades.csv", trade_rows)
    ranking = record_valuation(market, state, snapshot, rules, stamp)
    return {
        "executed": True,
        "stamp": stamp,
        "trading_days": state["trading_days"],
        "max_trading_days": max_days,
        "completed": just_completed,
        "trade_rows": trade_rows,
        "loss_trades": loss_trades,
        "ranking": ranking,
    }

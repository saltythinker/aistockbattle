from __future__ import annotations
import csv
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from src.agents import AGENT_IDS


def _data_dir(market: str) -> Path:
    p = Path("data") / market
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pos_qty(pos) -> float:
    return float(pos["qty"]) if isinstance(pos, dict) else float(pos)


def _pos_avg_cost(pos, fallback: float) -> float:
    return float(pos.get("avg_cost", fallback)) if isinstance(pos, dict) else fallback


def load_state(market: str, rules: dict) -> dict:
    path = _data_dir(market) / "state.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("last_session_id", None)
        return data
    return {
        "last_executed_date": None,
        "last_session_id": None,
        "trading_days": 0,
        "portfolios": {
            aid: {"cash": rules["initial_cash"], "positions": {}}
            for aid in AGENT_IDS
        },
    }


def save_state(market: str, state: dict) -> None:
    (_data_dir(market) / "state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_lessons(market: str) -> dict[str, list[dict]]:
    path = _data_dir(market) / "lessons.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {aid: [] for aid in AGENT_IDS}


def save_lessons(market: str, lessons: dict[str, list[dict]]) -> None:
    (_data_dir(market) / "lessons.json").write_text(
        json.dumps(lessons, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _append_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    if not rows:
        return
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        if not exists:
            w.writeheader()
        w.writerows(rows)


def record_valuation(market: str, state: dict, snapshot: dict, rules: dict, stamp: str) -> list[dict]:
    """現在値でNAV履歴を更新し、最新リターン順位リストを返す"""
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
) -> dict:
    """場中の現在値(成行)で即時約定し、損益・反省キュー・順位を返す"""
    now_local = datetime.now(ZoneInfo(rules["timezone"]))
    today_local = str(now_local.date())
    stamp = now_local.strftime("%Y-%m-%d %H:%M")

    cur_prices = {t: d["price"] for t, d in snapshot["stocks"].items()}
    cur_prices[snapshot["benchmark"]] = snapshot["benchmark_data"].get("price", 0.0)

    fee_rate = rules["fee_rate"]
    trade_rows: list[dict] = []
    loss_trades: list[dict] = []

    for aid in AGENT_IDS:
        pf = state["portfolios"][aid]
        dec = decisions.get(aid, {})
        orders = dec.get("orders", [])

        # 1) SELLを先に実行してキャッシュ確保・確定損益算出
        for o in [x for x in orders if x.get("action") == "SELL"]:
            t = o.get("ticker")
            pos = pf["positions"].get(t)
            qty = _pos_qty(pos) if pos else 0.0
            price = cur_prices.get(t, 0.0)
            if qty > 0 and price > 0:
                avg_cost = _pos_avg_cost(pos, price)
                buy_reason = pos.get("buy_reason", "") if isinstance(pos, dict) else ""
                buy_date = pos.get("buy_date", "") if isinstance(pos, dict) else ""

                proceeds = qty * price * (1 - fee_rate)
                cost_basis = qty * avg_cost * (1 + fee_rate)
                pnl_pct = round(((proceeds / cost_basis) - 1) * 100, 2) if cost_basis > 0 else 0.0

                pf["cash"] += proceeds
                del pf["positions"][t]
                trade_rows.append({
                    "date": stamp, "agent": aid, "action": "SELL", "ticker": t,
                    "qty": round(qty, 4), "price": price, "pnl_pct": pnl_pct,
                    "reason": o.get("reason", ""), "market_view": dec.get("market_view", ""),
                })
                if pnl_pct < 0 and aid not in ("index", "random"):
                    loss_trades.append({
                        "agent": aid, "ticker": t, "buy_date": buy_date, "sell_date": stamp,
                        "buy_price": avg_cost, "sell_price": price, "pnl_pct": pnl_pct,
                        "buy_reason": buy_reason, "sell_reason": o.get("reason", ""),
                    })

        # 2) BUYを実行
        nav = pf["cash"] + sum(_pos_qty(p) * cur_prices.get(t, 0.0) for t, p in pf["positions"].items())
        for o in [x for x in orders if x.get("action") == "BUY"]:
            t = o.get("ticker")
            price = cur_prices.get(t, 0.0)
            if not t or price <= 0:
                continue
            if t not in pf["positions"] and len(pf["positions"]) >= rules["max_positions"]:
                continue

            max_w = 0.99 if aid == "index" else rules["max_weight"]
            target_w = min(max(float(o.get("target_weight", 0.0)), 0.0), max_w)
            old_pos = pf["positions"].get(t)
            old_qty = _pos_qty(old_pos) if old_pos else 0.0
            old_avg = _pos_avg_cost(old_pos, price) if old_pos else price

            buy_budget = min(nav * target_w - old_qty * price, pf["cash"] / (1 + fee_rate))
            if buy_budget <= price * (0.01 if rules["fractional"] else 1.0):
                continue

            qty = round(buy_budget / price, 4) if rules["fractional"] else int(buy_budget // price)
            if qty <= 0:
                continue
            cost = qty * price * (1 + fee_rate)
            if cost > pf["cash"]:
                continue

            new_qty = round(old_qty + qty, 4)
            new_avg = round((old_qty * old_avg + qty * price) / new_qty, 2)
            pf["cash"] -= cost
            pf["positions"][t] = {
                "qty": new_qty,
                "avg_cost": new_avg,
                "buy_date": old_pos.get("buy_date", stamp) if isinstance(old_pos, dict) else stamp,
                "buy_reason": o.get("reason", ""),
            }
            trade_rows.append({
                "date": stamp, "agent": aid, "action": "BUY", "ticker": t,
                "qty": qty, "price": price, "pnl_pct": "",
                "reason": o.get("reason", ""), "market_view": dec.get("market_view", ""),
            })

    if state["last_executed_date"] != today_local:
        state["trading_days"] += 1
    state["last_executed_date"] = today_local
    state["last_session_id"] = f"{today_local}_{session}"
    save_state(market, state)

    _append_csv(
        _data_dir(market) / "trades.csv",
        ["date", "agent", "action", "ticker", "qty", "price", "pnl_pct", "reason", "market_view"],
        trade_rows,
    )
    ranking = record_valuation(market, state, snapshot, rules, stamp)
    return {
        "executed": True,
        "stamp": stamp,
        "trade_rows": trade_rows,
        "loss_trades": loss_trades,
        "ranking": ranking,
    }

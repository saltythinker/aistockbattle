from __future__ import annotations
import argparse
import json
import time
from pathlib import Path
from src.agents import AGENT_IDS, decide_for_agent, reflect_on_loss
from src.broker import (
    execute_pending_orders,
    load_lessons,
    load_state,
    record_eod_valuation,
    save_lessons,
    save_pending_orders,
)
from src.build_dashboard import build_dashboard
from src.data_fetcher import fetch_market_snapshot, fetch_news_bundle
from src.notifier import send_slack_report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--market", choices=["JP", "US"], required=True)
    parser.add_argument("--phase", choices=["decide", "execute"], required=True)
    args = parser.parse_args()

    universe = json.loads(Path("config/universe.json").read_text(encoding="utf-8"))[args.market]
    rules = json.loads(Path("config/rules.json").read_text(encoding="utf-8"))[args.market]
    state = load_state(args.market, rules)
    lessons = load_lessons(args.market)
    snapshot = fetch_market_snapshot(universe["tickers"], universe["benchmark"])

    if args.phase == "decide":
        record_eod_valuation(args.market, state, snapshot, rules)
        news_map = fetch_news_bundle(universe["tickers"], args.market)
        decisions = {}
        for aid in AGENT_IDS:
            print(f"[{args.market}] Deciding for {aid}...", flush=True)
            try:
                decisions[aid] = decide_for_agent(
                    aid,
                    args.market,
                    snapshot,
                    news_map,
                    state["portfolios"][aid],
                    rules,
                    past_lessons=lessons.get(aid, []),
                )
            except Exception as e:
                print(f"[{args.market}] WARN {aid} skipped due to API error: {e}", flush=True)
                decisions[aid] = {
                    "market_view": "API一時混雑のため本日は静観（ホールド）。",
                    "orders": [],
                }
            if aid not in ("index", "random"):
                time.sleep(5)
        save_pending_orders(args.market, decisions)
    else:
        result = execute_pending_orders(args.market, state, snapshot, rules)
        if result.get("executed"):
            new_lessons = []
            for lt in result["loss_trades"]:
                aid = lt["agent"]
                print(f"[{args.market}] Reflecting on loss for {aid} ({lt['ticker']})...", flush=True)
                try:
                    item = reflect_on_loss(aid, args.market, lt, lessons.get(aid, []))
                    lessons.setdefault(aid, []).append(item)
                    lessons[aid] = lessons[aid][-10:]
                    new_lessons.append(item)
                except Exception as e:
                    print(f"[{args.market}] WARN reflection skipped for {aid}: {e}", flush=True)
                time.sleep(5)
            if new_lessons:
                save_lessons(args.market, lessons)

            send_slack_report(
                market=args.market,
                trade_date=result["date"],
                ranking=result["ranking"],
                trade_rows=result["trade_rows"],
                new_lessons=new_lessons,
            )

    build_dashboard()


if __name__ == "__main__":
    main()

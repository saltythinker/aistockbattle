from __future__ import annotations
import argparse
import json
import time
from pathlib import Path
from src.agents import AGENT_IDS, decide_for_agent, reflect_on_loss
from src.broker import (
    execute_live_decisions,
    load_lessons,
    load_state,
    save_lessons,
)
from src.build_dashboard import build_dashboard
from src.data_fetcher import fetch_market_snapshot, fetch_news_bundle
from src.notifier import send_slack_report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--market", choices=["JP", "US"], required=True)
    parser.add_argument("--session", choices=["open", "mid", "close"], default="mid")
    parser.add_argument("--force", action="store_true", help="場外時間でも強制実行（手動テスト用）")
    args = parser.parse_args()

    universe = json.loads(Path("config/universe.json").read_text(encoding="utf-8"))[args.market]
    rules = json.loads(Path("config/rules.json").read_text(encoding="utf-8"))[args.market]
    state = load_state(args.market, rules)
    lessons = load_lessons(args.market)
    snapshot = fetch_market_snapshot(universe["tickers"], universe["benchmark"], rules["timezone"])

    if not snapshot["is_market_open"] and not args.force:
        print(f"[{args.market}] Market is closed (latest_bar={snapshot['latest_bar']}). Skip.", flush=True)
        build_dashboard()
        return

    news_map = fetch_news_bundle(universe["tickers"], args.market)
    decisions = {}
    for aid in AGENT_IDS:
        print(f"[{args.market}/{args.session}] Deciding for {aid}...", flush=True)
        try:
            decisions[aid] = decide_for_agent(
                aid,
                args.market,
                snapshot,
                news_map,
                state["portfolios"][aid],
                rules,
                past_lessons=lessons.get(aid, []),
                session=args.session,
            )
        except Exception as e:
            print(f"[{args.market}] WARN {aid} skipped due to API error: {e}", flush=True)
            decisions[aid] = {
                "market_view": "API一時混雑のためこのセッションは静観。",
                "orders": [],
            }
        if aid not in ("index", "random"):
            time.sleep(4)

    result = execute_live_decisions(args.market, state, snapshot, rules, decisions, args.session)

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
        time.sleep(4)
    if new_lessons:
        save_lessons(args.market, lessons)

    # 売買があったセッション、大引け前セッション、または手動テスト時はSlack通知
    if result["trade_rows"] or args.session == "close" or args.force:
        send_slack_report(
            market=args.market,
            trade_stamp=result["stamp"],
            session=args.session,
            ranking=result["ranking"],
            trade_rows=result["trade_rows"],
            new_lessons=new_lessons,
        )
    else:
        print(f"[{args.market}/{args.session}] No trades executed. Skip mid-session Slack ping.", flush=True)

    build_dashboard()


if __name__ == "__main__":
    main()

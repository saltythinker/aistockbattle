from __future__ import annotations
import argparse
from datetime import datetime
import json
import time
from pathlib import Path
from zoneinfo import ZoneInfo
from src.agents import AGENT_IDS, decide_for_agent, reflect_on_loss
from src.broker import (
    execute_live_decisions,
    load_lessons,
    load_state,
    reset_all_data,
    save_lessons,
    trigger_auto_sl_tp,
)
from src.build_dashboard import build_dashboard
from src.data_fetcher import fetch_market_snapshot, fetch_news_bundle
from src.notifier import send_slack_report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--market", choices=["JP", "US"], default="JP")
    parser.add_argument("--session", choices=["open", "mid", "close"], default="mid")
    parser.add_argument("--force", action="store_true", help="場外時間でも強制実行（手動テスト用）")
    parser.add_argument("--reset-only", action="store_true", help="日米全データをリセットしてダッシュボードを再構築")
    parser.add_argument("--reset-and-run", action="store_true", help="日米全データをリセットしてから指定市場を実行")
    args = parser.parse_args()

    all_rules = json.loads(Path("config/rules.json").read_text(encoding="utf-8"))
    if args.reset_only or args.reset_and_run:
        reset_all_data(all_rules)
        if args.reset_only:
            build_dashboard()
            print("[reset] Reset complete. Dashboard rebuilt.", flush=True)
            return

    universe = json.loads(Path("config/universe.json").read_text(encoding="utf-8"))[args.market]
    rules = all_rules[args.market]
    state = load_state(args.market, rules)
    lessons = load_lessons(args.market)
    market_tz = rules.get("timezone", "Asia/Tokyo" if args.market == "JP" else "America/New_York")
    today_local = str(datetime.now(ZoneInfo(market_tz)).date())
    max_days = int(rules.get("max_trading_days", 20))

    # 20営業日完結チェック（最終日の残りセッションは実行し、完結後・翌営業日以降は自動終了）
    if not args.force:
        if state.get("completed") or (
            state.get("trading_days", 0) >= max_days and state.get("last_executed_date") != today_local
        ):
            print(
                f"[{args.market}] Battle completed ({state.get('trading_days')}/{max_days} trading days). Skip.",
                flush=True,
            )
            build_dashboard()
            return

    snapshot = fetch_market_snapshot(universe["tickers"], universe["benchmark"], market_tz)
    if not snapshot["is_market_open"] and not args.force:
        print(f"[{args.market}] Market is closed (latest_bar={snapshot['latest_bar']}). Skip.", flush=True)
        build_dashboard()
        return

    # 1) 前回チェック以降の15分足高安で逆指値(SL)・指値(TP)がヒットしていれば自動約定
    pre_trades, pre_losses = trigger_auto_sl_tp(args.market, state, snapshot, rules)

    # 2) 新着ニュース取得＆8体（うち6体がLLM、1体がGoogle検索付き）の判断
    news_map = fetch_news_bundle(universe["tickers"], args.market)
    current_day_num = state["trading_days"] if state.get("last_executed_date") == today_local else state["trading_days"] + 1
    day_progress = f"{current_day_num}営業日目"

    decisions = {}
    for aid in AGENT_IDS:
        print(f"[{args.market}/{args.session}] ({day_progress}) Deciding for {aid}...", flush=True)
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
                day_progress=day_progress,
            )
        except Exception as e:
            print(f"[{args.market}] WARN {aid} skipped due to API error: {e}", flush=True)
            decisions[aid] = {
                "market_view": "API一時混雑のためこの時間は静観。",
                "orders": [],
                "model": "error_skip",
            }
        if aid not in ("index", "random"):
            time.sleep(4)

    # 3) 成行約定（スリッページ＋手数料込み）＆ ポートフォリオ保存
    result = execute_live_decisions(
        args.market,
        state,
        snapshot,
        rules,
        decisions,
        args.session,
        pre_trades=pre_trades,
        pre_losses=pre_losses,
    )

    # 4) 損失トレード（自動逆指値損切りを含む）の反省ルール学習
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

    # 5) 売買があった時間、大引け前、バトル完結時、または手動テスト時はSlack通知
    if result["trade_rows"] or args.session == "close" or result["completed"] or args.force:
        send_slack_report(
            market=args.market,
            trade_stamp=result["stamp"],
            session=args.session,
            ranking=result["ranking"],
            trade_rows=result["trade_rows"],
            new_lessons=new_lessons,
            trading_days=result["trading_days"],
            max_trading_days=result["max_trading_days"],
            completed=result["completed"],
        )
    else:
        print(f"[{args.market}/{args.session}] No trades executed. Skip Slack ping.", flush=True)

    build_dashboard()


if __name__ == "__main__":
    main()

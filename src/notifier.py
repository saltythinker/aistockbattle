from __future__ import annotations
import json
import os
import urllib.request
from src.agents import AGENT_LABELS, SESSION_LABELS


def send_slack_report(
    market: str,
    trade_stamp: str,
    session: str,
    ranking: list[dict],
    trade_rows: list[dict],
    new_lessons: list[dict],
    trading_days: int = 0,
    max_trading_days: int = 20,
    completed: bool = False,
) -> None:
    webhook_url = os.getenv("SLACK_WEBHOOK_URL", "").strip()
    if not webhook_url:
        print(f"[{market}] SLACK_WEBHOOK_URL is not set. Skip Slack notification.", flush=True)
        return

    rank_lines = [
        f"{i+1}位 *{AGENT_LABELS.get(r['agent'], r['agent'])}*: {r['return_pct']:+.2f}%"
        for i, r in enumerate(ranking)
    ]

    trade_lines = []
    for t in trade_rows:
        pnl_str = ""
        if t.get("action") == "SELL" and t.get("pnl_pct") not in ("", None):
            val = float(t["pnl_pct"])
            emoji = "🟢" if val >= 0 else "🔴"
            pnl_str = f" ({emoji} {val:+.2f}%)"
        tag = ""
        if t.get("model") == "auto_sl":
            tag = "🛑 "
        elif t.get("model") == "auto_tp":
            tag = "🎯 "
        name = AGENT_LABELS.get(t["agent"], t["agent"])
        trade_lines.append(
            f"• {tag}[{name}] *{t['action']}* `{t['ticker']}` @ {t['price']}{pnl_str} — {t['reason']}"
        )
    if not trade_lines:
        trade_lines = ["• この時間は売買なし（全AIホールド）"]

    sess_name = SESSION_LABELS.get(session, session)
    header_title = (
        f"🏁 【最終結果】AI株式対決 [{market}市場 / {trading_days}/{max_trading_days}営業日 完結]"
        if completed
        else f"📊 AI株式対決 [{market}市場 / {trading_days}/{max_trading_days}営業日目 / {trade_stamp}]"
    )
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": header_title},
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"セッション: *{sess_name}*"}],
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*🏆 リターン順位（8体対決）*\n" + "\n".join(rank_lines)},
        },
        {"type": "divider"},
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*📝 本セッションの約定*\n" + "\n".join(trade_lines[:20])},
        },
    ]

    if new_lessons:
        lesson_lines = [
            f"• *{AGENT_LABELS.get(l['agent'], l['agent'])}* (`{l['ticker']}` {l['pnl_pct']:+.2f}%)\n"
            f"　└ 敗因: {l['cause']}\n"
            f"　└ 新ルール: _{l['rule']}_"
            for l in new_lessons
        ]
        blocks.append({"type": "divider"})
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*🧠 損失トレードの反省ノート（次回判断へ自動反映）*\n" + "\n".join(lesson_lines)},
        })

    dash_url = os.getenv("DASHBOARD_URL", "").strip()
    if dash_url:
        blocks.append({
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"<{dash_url}|▶ ダッシュボードで保有株・リスク指標・グラフを見る>"}],
        })

    req = urllib.request.Request(
        webhook_url,
        data=json.dumps({"blocks": blocks}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        print(f"[{market}] Slack notified. status={res.status}", flush=True)

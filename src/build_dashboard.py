from __future__ import annotations
import csv
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from src.agents import AGENT_IDS, AGENT_LABELS

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>投資スタイル別AI 株式対決ダッシュボード</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; max-width: 1120px; margin: 0 auto; padding: 20px; background: #0f172a; color: #e2e8f0; }
  h1, h2 { color: #f8fafc; }
  .meta { color: #94a3b8; font-size: 0.9rem; margin-bottom: 24px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
  @media (max-width: 800px) { .grid { grid-template-columns: 1fr; } }
  .card { background: #1e293b; border-radius: 12px; padding: 18px; margin-bottom: 20px; }
  table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
  th, td { padding: 8px 10px; border-bottom: 1px solid #334155; text-align: left; vertical-align: top; }
  .pos { color: #4ade80; font-weight: bold; }
  .neg { color: #f87171; font-weight: bold; }
  .rule { color: #93c5fd; font-size: 0.84rem; display: block; margin-top: 3px; }
</style>
</head>
<body>
  <h1>投資スタイル別AI 株式対決（毎時リアルタイム・日米1ヶ月検証）</h1>
  <div class="meta">最終更新: __UPDATED__</div>

  <div class="card">
    <h2>総合ランキング（日米リターン%平均）</h2>
    <table id="rankTable"><thead><tr><th>順位</th><th>AIスタイル</th><th>日本株</th><th>米国株</th><th>総合平均</th></tr></thead><tbody></tbody></table>
  </div>

  <div class="grid">
    <div class="card"><h2>日本株 リターン推移 (%)</h2><canvas id="chartJP"></canvas></div>
    <div class="card"><h2>米国株 リターン推移 (%)</h2><canvas id="chartUS"></canvas></div>
  </div>

  <div class="grid">
    <div class="card"><h2>日本株 AI反省ノート（自動学習ルール）</h2><table id="lesJP"><thead><tr><th>日時</th><th>AI</th><th>敗因と改善ルール</th></tr></thead><tbody></tbody></table></div>
    <div class="card"><h2>米国株 AI反省ノート（自動学習ルール）</h2><table id="lesUS"><thead><tr><th>日時</th><th>AI</th><th>敗因と改善ルール</th></tr></thead><tbody></tbody></table></div>
  </div>

  <div class="grid">
    <div class="card"><h2>日本株 最新売買ログ</h2><table id="logJP"><thead><tr><th>日時</th><th>AI</th><th>売買</th><th>銘柄</th><th>損益</th><th>理由</th></tr></thead><tbody></tbody></table></div>
    <div class="card"><h2>米国株 最新売買ログ</h2><table id="logUS"><thead><tr><th>日時</th><th>AI</th><th>売買</th><th>銘柄</th><th>損益</th><th>理由</th></tr></thead><tbody></tbody></table></div>
  </div>

<script>
const DATA = __DATA_JSON__;
const LABELS = __LABELS_JSON__;
const COLORS = ["#38bdf8","#fbbf24","#4ade80","#f472b6","#c084fc","#94a3b8","#fb7185"];
const IDS = Object.keys(LABELS);

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
}
function latestVal(market, aid) {
  const arr = (DATA[market].series[aid] || []).filter(v => v !== null);
  return arr.length ? arr[arr.length - 1] : 0;
}
function fmt(v) {
  if (v === "" || v === null || v === undefined) return "-";
  const num = Number(v);
  const cls = num >= 0 ? "pos" : "neg";
  return `<span class="${cls}">${num >= 0 ? "+" : ""}${num.toFixed(2)}%</span>`;
}

const rows = IDS.map(aid => {
  const jp = latestVal("JP", aid), us = latestVal("US", aid);
  return { aid, jp, us, avg: (jp + us) / 2 };
}).sort((a, b) => b.avg - a.avg);

document.querySelector("#rankTable tbody").innerHTML = rows.map((r, i) =>
  `<tr><td>${i+1}</td><td>${esc(LABELS[r.aid])}</td><td>${fmt(r.jp)}</td><td>${fmt(r.us)}</td><td>${fmt(r.avg)}</td></tr>`
).join("");

["JP", "US"].forEach(m => {
  new Chart(document.getElementById("chart" + m), {
    type: "line",
    data: {
      labels: DATA[m].dates,
      datasets: IDS.map((aid, idx) => ({
        label: LABELS[aid],
        data: DATA[m].series[aid],
        borderColor: COLORS[idx % COLORS.length],
        tension: 0.2,
        pointRadius: 2,
        spanGaps: true
      }))
    },
    options: {
      plugins: { legend: { labels: { color: "#cbd5e1" } } },
      scales: { x: { ticks: { color: "#94a3b8", maxTicksLimit: 8 } }, y: { ticks: { color: "#94a3b8" } } }
    }
  });
  document.querySelector(`#les${m} tbody`).innerHTML = DATA[m].lessons.map(l =>
    `<tr><td>${esc(l.date)}</td><td>${esc(LABELS[l.agent] || l.agent)}<br>${fmt(l.pnl_pct)}</td><td>${esc(l.cause)}<span class="rule">→ ${esc(l.rule)}</span></td></tr>`
  ).join("") || `<tr><td colspan="3">まだ損失反省はありません</td></tr>`;

  document.querySelector(`#log${m} tbody`).innerHTML = DATA[m].trades.map(t =>
    `<tr><td>${esc(t.date)}</td><td>${esc(LABELS[t.agent] || t.agent)}</td><td>${esc(t.action)}</td><td>${esc(t.ticker)}</td><td>${fmt(t.pnl_pct)}</td><td>${esc(t.reason)}</td></tr>`
  ).join("") || `<tr><td colspan="6">まだ売買履歴はありません</td></tr>`;
});
</script>
</body>
</html>
"""


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _read_lessons(path: Path) -> list[dict]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    flat = [item for items in raw.values() for item in items]
    return sorted(flat, key=lambda x: x.get("date", ""), reverse=True)[:15]


def build_dashboard() -> None:
    payload = {}
    for m in ["JP", "US"]:
        hist = _read_csv(Path("data") / m / "history.csv")
        trades = _read_csv(Path("data") / m / "trades.csv")[-30:]
        lessons = _read_lessons(Path("data") / m / "lessons.json")
        dates = sorted({r["date"] for r in hist})
        series = {aid: [] for aid in AGENT_IDS}
        lookup = {(r["date"], r["agent"]): float(r["return_pct"]) for r in hist}
        for d in dates:
            for aid in AGENT_IDS:
                series[aid].append(lookup.get((d, aid), None))
        payload[m] = {
            "dates": dates,
            "series": series,
            "trades": list(reversed(trades)),
            "lessons": lessons,
        }

    updated = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M JST")
    html = (
        HTML_TEMPLATE
        .replace("__UPDATED__", updated)
        .replace("__DATA_JSON__", json.dumps(payload, ensure_ascii=False))
        .replace("__LABELS_JSON__", json.dumps(AGENT_LABELS, ensure_ascii=False))
    )
    docs_dir = Path("docs")
    docs_dir.mkdir(exist_ok=True)
    (docs_dir / "index.html").write_text(html, encoding="utf-8")

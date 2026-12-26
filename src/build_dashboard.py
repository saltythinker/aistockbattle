from __future__ import annotations
import csv
import json
import math
from datetime import datetime, timezone, timedelta
from pathlib import Path
from src.agents import AGENT_IDS, AGENT_LABELS

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>投資スタイル別AI 株式対決ダッシュボード（8体・20営業日対決）</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<style>
  :root {
    color-scheme: dark;
    /* Spacing Scale (Strict 4px / 8px) */
    --space-1: 4px;
    --space-2: 8px;
    --space-3: 12px;
    --space-4: 16px;
    --space-6: 24px;
    --space-8: 32px;
    /* Typography Scale (Min 12px, 4px line-height grid) */
    --text-xs: 12px;
    --lh-xs: 16px;
    --text-sm: 14px;
    --lh-sm: 20px;
    --text-md: 16px;
    --lh-md: 24px;
    --text-lg: 20px;
    --lh-lg: 28px;
    --text-xl: 24px;
    --lh-xl: 32px;
    /* Dark-Mode Tonal Elevation */
    --surface-0: #0b1120;
    --surface-1: #111827;
    --surface-2: #172033;
    --surface-3: #1e293b;
    --border-subtle: rgba(148, 163, 184, 0.16);
    --border-strong: rgba(148, 163, 184, 0.32);
    /* Text & Semantic Colors */
    --text-primary: #f1f5f9;
    --text-secondary: #cbd5e1;
    --text-muted: #94a3b8;
    --accent-primary: #38bdf8;
    --accent-star: #f97316;
    --color-pos: #4ade80;
    --color-neg: #f87171;
    --focus-ring: #38bdf8;
    /* Corner Radii (Nested) */
    --radius-sm: 8px;
    --radius-md: 12px;
    --radius-lg: 16px;
    --radius-pill: 9999px;
  }
  *, *::before, *::after { box-sizing: border-box; }
  body {
    font-family: "Inter", "Hiragino Kaku Gothic ProN", "Yu Gothic", "Meiryo", system-ui, -apple-system, sans-serif;
    max-width: 1440px;
    margin: 0 auto;
    padding: var(--space-4);
    background-color: var(--surface-0);
    color: var(--text-primary);
    font-size: var(--text-sm);
    line-height: var(--lh-sm);
    -webkit-font-smoothing: antialiased;
  }
  :focus-visible {
    outline: 2px solid var(--focus-ring);
    outline-offset: 2px;
  }
  .tabular-nums { font-variant-numeric: tabular-nums; }
  header.page-header { margin-bottom: var(--space-6); }
  h1 {
    color: var(--text-primary);
    font-size: var(--text-xl);
    line-height: var(--lh-xl);
    font-weight: 700;
    letter-spacing: -0.01em;
    margin: 0 0 var(--space-3) 0;
  }
  h2 {
    color: var(--text-primary);
    font-size: var(--text-md);
    line-height: var(--lh-md);
    font-weight: 700;
    margin: 0 0 var(--space-4) 0;
  }
  .meta {
    color: var(--text-muted);
    font-size: var(--text-sm);
    line-height: var(--lh-sm);
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-3);
    align-items: center;
  }
  .pill {
    background-color: var(--surface-2);
    border: 1px solid var(--border-strong);
    padding: var(--space-1) var(--space-3);
    border-radius: var(--radius-pill);
    color: var(--text-primary);
    font-size: var(--text-xs);
    line-height: var(--lh-xs);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .pill-done {
    background-color: #14532d;
    border-color: #22c55e;
    color: #bbf7d0;
  }
  main {
    display: flex;
    flex-direction: column;
    gap: var(--space-6);
  }
  .grid {
    display: grid;
    grid-template-columns: 1fr;
    gap: var(--space-4);
  }
  .pf-grid {
    display: grid;
    grid-template-columns: 1fr;
    gap: var(--space-4);
  }
  .card {
    background-color: var(--surface-1);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-lg);
    padding: var(--space-4);
    min-width: 0;
  }
  .table-wrap {
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
  }
  .chart-wrap {
    position: relative;
    width: 100%;
    min-height: 280px;
  }
  .pf-card {
    background-color: var(--surface-2);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-md);
    padding: var(--space-4);
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
  }
  .pf-card.star {
    border-color: var(--accent-star);
  }
  .pf-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: var(--space-2);
  }
  .pf-name {
    font-weight: 700;
    font-size: var(--text-sm);
    line-height: var(--lh-sm);
    color: var(--text-primary);
  }
  .pf-view {
    font-size: var(--text-xs);
    line-height: var(--lh-xs);
    color: var(--text-secondary);
  }
  .pf-pos {
    font-size: var(--text-xs);
    line-height: var(--lh-xs);
    padding-top: var(--space-2);
    border-top: 1px dashed var(--border-strong);
  }
  .pf-sub {
    color: var(--text-muted);
    font-size: var(--text-xs);
    line-height: var(--lh-xs);
    margin-top: var(--space-1);
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: var(--text-sm);
    line-height: var(--lh-sm);
    font-variant-numeric: tabular-nums;
  }
  th, td {
    padding: var(--space-3) var(--space-2);
    border-bottom: 1px solid var(--border-subtle);
    text-align: left;
    vertical-align: top;
  }
  thead th {
    background-color: var(--surface-2);
    color: var(--text-muted);
    font-size: var(--text-xs);
    line-height: var(--lh-xs);
    font-weight: 600;
    white-space: nowrap;
  }
  tbody tr:hover {
    background-color: rgba(30, 41, 59, 0.45);
  }
  .pos { color: var(--color-pos); font-weight: 700; }
  .neg { color: var(--color-neg); font-weight: 700; }
  .muted { color: var(--text-muted); font-size: var(--text-xs); line-height: var(--lh-xs); }
  .rule { color: #93c5fd; font-size: var(--text-xs); line-height: var(--lh-xs); display: block; margin-top: var(--space-1); }
  .badge {
    display: inline-block;
    padding: var(--space-1) var(--space-2);
    border-radius: var(--radius-sm);
    font-size: var(--text-xs);
    line-height: var(--lh-xs);
    font-weight: 600;
    background-color: var(--surface-3);
    color: var(--text-primary);
    margin-right: var(--space-1);
  }
  .badge-search { background-color: #9a3412; color: #ffedd5; }
  .badge-sl { background-color: #7f1d1d; color: #fecaca; }
  .badge-tp { background-color: #14532d; color: #bbf7d0; }
  .tabs {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
    margin-bottom: var(--space-4);
  }
  .tab-btn {
    min-height: 44px;
    background-color: var(--surface-2);
    color: var(--text-secondary);
    border: 1px solid var(--border-strong);
    padding: var(--space-2) var(--space-4);
    border-radius: var(--radius-sm);
    cursor: pointer;
    font-size: var(--text-sm);
    line-height: var(--lh-sm);
    font-weight: 600;
    transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
  }
  .tab-btn:hover {
    background-color: var(--surface-3);
    color: var(--text-primary);
  }
  .tab-btn.active {
    background-color: var(--accent-primary);
    border-color: var(--accent-primary);
    color: #0b1120;
  }
  /* M3 Window Size Classes */
  @media (min-width: 600px) {
    body { padding: var(--space-6); }
    .card { padding: var(--space-6); }
    .pf-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (min-width: 840px) {
    .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-6); }
  }
  @media (min-width: 1200px) {
    .pf-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  }
  @media (min-width: 1600px) {
    .pf-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      transition-duration: 0.01ms !important;
      scroll-behavior: auto !important;
    }
  }
</style>
</head>
<body>
  <header class="page-header">
    <h1>投資スタイル別AI 株式対決 v4（8体・毎時リアルタイム・20営業日検証）</h1>
    <div class="meta">
      <span class="tabular-nums">最終更新: __UPDATED__</span>
      <span class="pill" id="progJP"></span>
      <span class="pill" id="progUS"></span>
    </div>
  </header>

  <main>
    <section class="card" aria-labelledby="rankHeading">
      <h2 id="rankHeading">総合ランキング ＆ 実力・リスク評価指標</h2>
      <div class="table-wrap">
        <table id="rankTable">
          <thead>
            <tr>
              <th>順位</th><th>AIスタイル</th><th>総合平均</th><th>日本株</th><th>米国株</th>
              <th>最大DD(日/米)</th><th>勝率</th><th>PF</th><th>シャープ(日/米)</th><th>売買回数</th><th>累計コスト(日/米)</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </section>

    <div class="grid">
      <section class="card" aria-labelledby="chartJPHeading">
        <h2 id="chartJPHeading">日本株 リターン推移 (%)</h2>
        <div class="chart-wrap"><canvas id="chartJP"></canvas></div>
      </section>
      <section class="card" aria-labelledby="chartUSHeading">
        <h2 id="chartUSHeading">米国株 リターン推移 (%)</h2>
        <div class="chart-wrap"><canvas id="chartUS"></canvas></div>
      </section>
    </div>

    <section class="card" aria-labelledby="holdingsHeading">
      <h2 id="holdingsHeading">現在の保有ポートフォリオ ＆ AI最新相場観</h2>
      <div class="tabs" role="tablist" aria-label="市場切替">
        <button type="button" role="tab" aria-selected="true" class="tab-btn active" id="btnJP" onclick="renderHoldings('JP')">日本株 (JP)</button>
        <button type="button" role="tab" aria-selected="false" class="tab-btn" id="btnUS" onclick="renderHoldings('US')">米国株 (US)</button>
      </div>
      <div class="pf-grid" id="holdingsGrid"></div>
    </section>

    <div class="grid">
      <section class="card" aria-labelledby="lesJPHeading">
        <h2 id="lesJPHeading">日本株 AI反省ノート（自動学習ルール）</h2>
        <div class="table-wrap">
          <table id="lesJP"><thead><tr><th>日時</th><th>AI</th><th>敗因と改善ルール</th></tr></thead><tbody></tbody></table>
        </div>
      </section>
      <section class="card" aria-labelledby="lesUSHeading">
        <h2 id="lesUSHeading">米国株 AI反省ノート（自動学習ルール）</h2>
        <div class="table-wrap">
          <table id="lesUS"><thead><tr><th>日時</th><th>AI</th><th>敗因と改善ルール</th></tr></thead><tbody></tbody></table>
        </div>
      </section>
    </div>

    <div class="grid">
      <section class="card" aria-labelledby="logJPHeading">
        <h2 id="logJPHeading">日本株 最新売買ログ</h2>
        <div class="table-wrap">
          <table id="logJP"><thead><tr><th>日時</th><th>AI</th><th>売買</th><th>銘柄</th><th>損益</th><th>理由 / モデル</th></tr></thead><tbody></tbody></table>
        </div>
      </section>
      <section class="card" aria-labelledby="logUSHeading">
        <h2 id="logUSHeading">米国株 最新売買ログ</h2>
        <div class="table-wrap">
          <table id="logUS"><thead><tr><th>日時</th><th>AI</th><th>売買</th><th>銘柄</th><th>損益</th><th>理由 / モデル</th></tr></thead><tbody></tbody></table>
        </div>
      </section>
    </div>
  </main>

<script>
const DATA = __DATA_JSON__;
const LABELS = __LABELS_JSON__;
// 8体分の高視認性カラー（先頭: Geminiオールラウンダー＝鮮やかオレンジ）
const COLORS = ["#f97316","#38bdf8","#fbbf24","#4ade80","#f472b6","#c084fc","#94a3b8","#fb7185"];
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
  return `<span class="${cls} tabular-nums">${num >= 0 ? "+" : ""}${num.toFixed(2)}%</span>`;
}
function fmtNum(v, suffix="") {
  if (v === null || v === undefined) return "-";
  return `${Number(v).toFixed(2)}${suffix}`;
}

["JP", "US"].forEach(m => {
  const p = DATA[m].progress || { start_date: "2026-12-22", trading_days: 0, max_trading_days: 20, completed: false };
  const el = document.getElementById("prog" + m);
  const label = m === "JP" ? "日本株" : "米国株";
  el.textContent = p.completed
    ? `🏁 ${label}: ${p.trading_days}/${p.max_trading_days}営業日 完結 (${p.start_date}〜)`
    : `${label}: ${p.trading_days}/${p.max_trading_days}営業日 (${p.start_date}〜)`;
  if (p.completed) el.classList.add("pill-done");
});

const rows = IDS.map(aid => {
  const jp = latestVal("JP", aid), us = latestVal("US", aid);
  const mJP = DATA.JP.metrics[aid] || {}, mUS = DATA.US.metrics[aid] || {};
  const wins = (mJP.wins || 0) + (mUS.wins || 0);
  const sells = (mJP.sell_count || 0) + (mUS.sell_count || 0);
  const grossWin = (mJP.gross_win || 0) + (mUS.gross_win || 0);
  const grossLoss = (mJP.gross_loss || 0) + (mUS.gross_loss || 0);
  const winRate = sells > 0 ? (wins / sells * 100) : null;
  const pf = grossLoss > 0 ? (grossWin / grossLoss) : (grossWin > 0 ? 99.9 : null);
  const trades = (mJP.trade_count || 0) + (mUS.trade_count || 0);
  return { aid, jp, us, avg: (jp + us) / 2, mJP, mUS, winRate, pf, trades };
}).sort((a, b) => b.avg - a.avg);

document.querySelector("#rankTable tbody").innerHTML = rows.map((r, i) => `
  <tr>
    <td>${i+1}</td>
    <td><strong>${esc(LABELS[r.aid])}</strong></td>
    <td>${fmt(r.avg)}</td>
    <td>${fmt(r.jp)}</td>
    <td>${fmt(r.us)}</td>
    <td class="neg">${fmtNum(r.mJP.max_dd, "%")} / ${fmtNum(r.mUS.max_dd, "%")}</td>
    <td>${r.winRate !== null ? r.winRate.toFixed(0) + "%" : "-"}</td>
    <td>${r.pf !== null ? (r.pf >= 99 ? "∞" : r.pf.toFixed(2)) : "-"}</td>
    <td>${r.mJP.sharpe !== null && r.mJP.sharpe !== undefined ? r.mJP.sharpe.toFixed(2) : "-"} / ${r.mUS.sharpe !== null && r.mUS.sharpe !== undefined ? r.mUS.sharpe.toFixed(2) : "-"}</td>
    <td>${r.trades}回</td>
    <td class="muted">¥${Math.round(r.mJP.total_fees || 0).toLocaleString()} / $${(r.mUS.total_fees || 0).toFixed(2)}</td>
  </tr>
`).join("");

function renderHoldings(market) {
  const btnJP = document.getElementById("btnJP");
  const btnUS = document.getElementById("btnUS");
  btnJP.classList.toggle("active", market === "JP");
  btnUS.classList.toggle("active", market === "US");
  btnJP.setAttribute("aria-selected", market === "JP" ? "true" : "false");
  btnUS.setAttribute("aria-selected", market === "US" ? "true" : "false");
  const cur = market === "JP" ? "¥" : "$";
  const grid = document.getElementById("holdingsGrid");
  grid.innerHTML = IDS.map(aid => {
    const h = DATA[market].holdings[aid] || { cash_ratio: 100, market_view: "", positions: [], return_pct: 0, last_model: "" };
    const isStar = aid === "gemini_allrounder";
    const modelBadge = h.last_model
      ? `<span class="badge ${h.last_model.includes('+search') ? 'badge-search' : ''}">${esc(h.last_model)}</span>`
      : "";
    const posHtml = h.positions.length ? h.positions.map(p => `
      <div class="pf-pos">
        <div><strong>${esc(p.ticker)}</strong> <span class="badge">${p.weight.toFixed(1)}%</span> ${fmt(p.pnl_pct)}
          <span class="muted tabular-nums">(${cur}${p.avg_cost} → ${cur}${p.cur_price})</span>
        </div>
        <div class="pf-sub">${esc(p.buy_reason || "理由記録なし")}
          ${p.sl_pct ? ` | <span class="neg">SL:-${p.sl_pct}%</span>` : ""}
          ${p.tp_pct ? ` | <span class="pos">TP:+${p.tp_pct}%</span>` : ""}
        </div>
      </div>
    `).join("") : `<div class="pf-pos muted">現在ノーポジション（現金100%待機中）</div>`;
    return `
      <article class="pf-card ${isStar ? 'star' : ''}">
        <div class="pf-head">
          <span class="pf-name">${esc(LABELS[aid])}</span>
          <span class="tabular-nums">${fmt(h.return_pct)} <span class="muted">現金 ${h.cash_ratio.toFixed(0)}%</span></span>
        </div>
        <div class="pf-view">${esc(h.market_view || "まだコメントはありません")} ${modelBadge}</div>
        ${posHtml}
      </article>
    `;
  }).join("");
}
renderHoldings("JP");

["JP", "US"].forEach(m => {
  new Chart(document.getElementById("chart" + m), {
    type: "line",
    data: {
      labels: DATA[m].dates,
      datasets: IDS.map((aid, idx) => ({
        label: LABELS[aid],
        data: DATA[m].series[aid],
        borderColor: COLORS[idx % COLORS.length],
        borderWidth: aid === "gemini_allrounder" ? 3 : 2,
        tension: 0.2,
        pointRadius: 2,
        spanGaps: true
      }))
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          labels: {
            color: "#cbd5e1",
            font: { size: 12 }
          }
        }
      },
      scales: {
        x: {
          ticks: {
            color: "#94a3b8",
            maxTicksLimit: 8,
            font: { size: 12 }
          },
          grid: { color: "rgba(148, 163, 184, 0.12)" }
        },
        y: {
          ticks: {
            color: "#94a3b8",
            font: { size: 12 }
          },
          grid: { color: "rgba(148, 163, 184, 0.12)" }
        }
      }
    }
  });
  document.querySelector(`#les${m} tbody`).innerHTML = DATA[m].lessons.map(l =>
    `<tr><td>${esc(l.date)}</td><td>${esc(LABELS[l.agent] || l.agent)}<br>${fmt(l.pnl_pct)}</td><td>${esc(l.cause)}<span class="rule">→ ${esc(l.rule)}</span></td></tr>`
  ).join("") || `<tr><td colspan="3" class="muted">まだ損失反省はありません</td></tr>`;

  document.querySelector(`#log${m} tbody`).innerHTML = DATA[m].trades.map(t => {
    let badge = "";
    if (t.model === "auto_sl") badge = `<span class="badge badge-sl">SL損切</span>`;
    else if (t.model === "auto_tp") badge = `<span class="badge badge-tp">TP利確</span>`;
    else if (t.model && t.model.includes("+search")) badge = `<span class="badge badge-search">${esc(t.model)}</span>`;
    else if (t.model) badge = `<span class="badge">${esc(t.model)}</span>`;
    return `<tr><td>${esc(t.date)}</td><td>${esc(LABELS[t.agent] || t.agent)}</td><td>${esc(t.action)}</td><td>${esc(t.ticker)}</td><td>${fmt(t.pnl_pct)}</td><td>${badge}${esc(t.reason)}</td></tr>`;
  }).join("") || `<tr><td colspan="6" class="muted">まだ売買履歴はありません</td></tr>`;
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


def _read_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _read_lessons(path: Path) -> list[dict]:
    raw = _read_json(path, {})
    flat = [item for items in raw.values() for item in items]
    return sorted(flat, key=lambda x: x.get("date", ""), reverse=True)[:15]


def _calc_metrics(hist_rows: list[dict], trade_rows: list[dict], state: dict, market: str) -> dict:
    periods_per_year = 252 * (6 if market == "JP" else 7)
    metrics = {}
    for aid in AGENT_IDS:
        navs = [float(r["nav"]) for r in hist_rows if r["agent"] == aid and r.get("nav")]
        max_dd = 0.0
        peak = 0.0
        for v in navs:
            if v > peak:
                peak = v
            if peak > 0:
                dd = (v / peak - 1) * 100
                if dd < max_dd:
                    max_dd = dd

        sharpe = None
        if len(navs) >= 3:
            rets = [(navs[i] / navs[i - 1] - 1) for i in range(1, len(navs)) if navs[i - 1] > 0]
            if len(rets) >= 2:
                mean_r = sum(rets) / len(rets)
                var_r = sum((x - mean_r) ** 2 for x in rets) / (len(rets) - 1)
                std_r = math.sqrt(var_r)
                if std_r > 1e-9:
                    sharpe = round((mean_r / std_r) * math.sqrt(periods_per_year), 2)

        a_trades = [t for t in trade_rows if t.get("agent") == aid]
        sell_pnls = [
            float(t["pnl_pct"])
            for t in a_trades
            if t.get("action") == "SELL" and t.get("pnl_pct") not in ("", None)
        ]
        wins = sum(1 for p in sell_pnls if p > 0)
        gross_win = round(sum(p for p in sell_pnls if p > 0), 2)
        gross_loss = round(sum(-p for p in sell_pnls if p < 0), 2)
        pf_state = state.get("portfolios", {}).get(aid, {})

        metrics[aid] = {
            "max_dd": round(max_dd, 2),
            "sharpe": sharpe,
            "trade_count": len(a_trades),
            "sell_count": len(sell_pnls),
            "wins": wins,
            "gross_win": gross_win,
            "gross_loss": gross_loss,
            "total_fees": round(float(pf_state.get("total_fees", 0.0)), 2),
        }
    return metrics


def _extract_holdings(state: dict, rules: dict) -> dict:
    last_prices = state.get("last_prices", {})
    init_cash = float(rules.get("initial_cash", 1000000.0))
    out = {}
    for aid in AGENT_IDS:
        pf = state.get("portfolios", {}).get(aid, {"cash": init_cash, "positions": {}})
        cash = float(pf.get("cash", init_cash))
        pos_list = []
        total_pos_val = 0.0
        for t, pos in pf.get("positions", {}).items():
            qty = float(pos["qty"]) if isinstance(pos, dict) else float(pos)
            avg_c = float(pos.get("avg_cost", 0.0)) if isinstance(pos, dict) else 0.0
            cur_p = float(last_prices.get(t, avg_c))
            val = qty * cur_p
            total_pos_val += val
            pnl_pct = ((cur_p / avg_c) - 1) * 100 if avg_c > 0 else 0.0
            pos_list.append({
                "ticker": t,
                "qty": qty,
                "avg_cost": round(avg_c, 2),
                "cur_price": round(cur_p, 2),
                "val": val,
                "pnl_pct": round(pnl_pct, 2),
                "buy_reason": pos.get("buy_reason", "") if isinstance(pos, dict) else "",
                "sl_pct": pos.get("stop_loss_pct") if isinstance(pos, dict) else None,
                "tp_pct": pos.get("take_profit_pct") if isinstance(pos, dict) else None,
            })
        nav = cash + total_pos_val
        for p in pos_list:
            p["weight"] = round((p["val"] / nav) * 100, 1) if nav > 0 else 0.0
            del p["val"]
        pos_list.sort(key=lambda x: x["weight"], reverse=True)
        out[aid] = {
            "return_pct": round((nav / init_cash - 1) * 100, 2) if init_cash > 0 else 0.0,
            "cash_ratio": round((cash / nav) * 100, 1) if nav > 0 else 100.0,
            "market_view": pf.get("last_market_view", ""),
            "last_model": pf.get("last_model", ""),
            "positions": pos_list,
        }
    return out


def build_dashboard() -> None:
    all_rules = _read_json(Path("config/rules.json"), {})
    payload = {}
    for m in ["JP", "US"]:
        hist = _read_csv(Path("data") / m / "history.csv")
        all_trades = _read_csv(Path("data") / m / "trades.csv")
        recent_trades = all_trades[-40:]
        lessons = _read_lessons(Path("data") / m / "lessons.json")
        state = _read_json(Path("data") / m / "state.json", {})
        rules = all_rules.get(m, {"initial_cash": 1000000.0 if m == "JP" else 10000.0})

        dates = sorted({r["date"] for r in hist})
        series = {aid: [] for aid in AGENT_IDS}
        lookup = {(r["date"], r["agent"]): float(r["return_pct"]) for r in hist}
        for d in dates:
            for aid in AGENT_IDS:
                series[aid].append(lookup.get((d, aid), None))

        payload[m] = {
            "dates": dates,
            "series": series,
            "trades": list(reversed(recent_trades)),
            "lessons": lessons,
            "metrics": _calc_metrics(hist, all_trades, state, m),
            "holdings": _extract_holdings(state, rules),
            "progress": {
                "start_date": state.get("start_date", rules.get("start_date", "2026-12-22")),
                "trading_days": int(state.get("trading_days", 0)),
                "max_trading_days": int(state.get("max_trading_days", rules.get("max_trading_days", 20))),
                "completed": bool(state.get("completed", False)),
            },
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

from __future__ import annotations
from calendar import timegm
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import socket
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo
import feedparser
import numpy as np
import pandas as pd
import yfinance as yf

socket.setdefaulttimeout(10)


def _extract_ticker_df(raw: pd.DataFrame, ticker: str, single: bool) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    if single:
        df = raw.copy()
    else:
        if not isinstance(raw.columns, pd.MultiIndex) or ticker not in raw.columns.get_level_values(0):
            return pd.DataFrame()
        df = raw[ticker].copy()
    return df.dropna(subset=["Close"])


def _calc_rsi_series(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def _calc_rsi_last_two(series: pd.Series, period: int = 14) -> tuple[float, float]:
    rsi = _calc_rsi_series(series, period)
    cur = round(float(rsi.iloc[-1]), 1) if len(rsi) >= 1 and pd.notna(rsi.iloc[-1]) else 50.0
    prev = round(float(rsi.iloc[-2]), 1) if len(rsi) >= 2 and pd.notna(rsi.iloc[-2]) else cur
    return cur, prev


def _to_utc_iso(ts) -> str:
    if ts.tzinfo is None:
        dt = ts.to_pydatetime().replace(tzinfo=timezone.utc)
    else:
        dt = ts.to_pydatetime().astimezone(timezone.utc)
    return dt.isoformat()


def fetch_market_snapshot(tickers: list[str], benchmark: str, market_tz: str) -> dict:
    """日足テクニカル(変化量付き) + 場中15分足の現在値・高安バー + 市場ブレッドスを統合取得"""
    print(f"[data] Fetching daily & intraday price data for {len(tickers)} tickers...", flush=True)
    all_symbols = list(dict.fromkeys(tickers + [benchmark, "^VIX"]))
    single = len(all_symbols) == 1

    raw_daily = yf.download(
        all_symbols,
        period="6mo",
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        threads=False,
        timeout=15,
        progress=False,
    )
    raw_intra = yf.download(
        all_symbols,
        period="5d",
        interval="15m",
        auto_adjust=True,
        group_by="ticker",
        threads=False,
        timeout=15,
        progress=False,
    )

    tz = ZoneInfo(market_tz)
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(tz)
    today_local = now_local.date()

    bench_intra = _extract_ticker_df(raw_intra, benchmark, single)
    is_market_open = False
    latest_bar_str = ""
    if not bench_intra.empty:
        last_ts = bench_intra.index[-1]
        if last_ts.tzinfo is None:
            last_ts_utc = last_ts.to_pydatetime().replace(tzinfo=timezone.utc)
        else:
            last_ts_utc = last_ts.to_pydatetime().astimezone(timezone.utc)
        age_minutes = (now_utc - last_ts_utc).total_seconds() / 60.0
        last_local = last_ts_utc.astimezone(tz)
        latest_bar_str = last_local.strftime("%Y-%m-%d %H:%M")
        if last_local.date() == today_local and age_minutes <= 90:
            is_market_open = True

    metrics: dict[str, dict] = {}
    intra_bars: dict[str, list[dict]] = {}

    for sym in all_symbols:
        df = _extract_ticker_df(raw_daily, sym, single)
        if len(df) < 30:
            continue
        close_s = df["Close"]
        vol_s = df["Volume"]

        intra_df = _extract_ticker_df(raw_intra, sym, single)
        if not intra_df.empty:
            cur_price = float(intra_df["Close"].iloc[-1])
            ref_1h = float(intra_df["Close"].iloc[-5]) if len(intra_df) >= 5 else float(intra_df["Close"].iloc[0])
            ret_1h = ((cur_price / ref_1h) - 1) * 100 if ref_1h > 0 else 0.0
            intra_local_dates = intra_df.index.tz_convert(tz).date if intra_df.index.tzinfo else intra_df.index.date
            today_bars = intra_df[intra_local_dates == intra_local_dates[-1]]
            day_open = float(today_bars["Open"].iloc[0]) if not today_bars.empty else float(df["Open"].iloc[-1])
            intraday_ret = ((cur_price / day_open) - 1) * 100 if day_open > 0 else 0.0
            intra_rsi, _ = _calc_rsi_last_two(intra_df["Close"], 14)

            # 直近2日分の15分足OHLCバーをSL/TP判定用に保持（LLMには渡さない）
            recent_bars = []
            for ts, row in intra_df.tail(60).iterrows():
                recent_bars.append({
                    "ts_utc": _to_utc_iso(ts),
                    "open": round(float(row["Open"]), 2) if pd.notna(row.get("Open")) else round(float(row["Close"]), 2),
                    "high": round(float(row["High"]), 2) if pd.notna(row.get("High")) else round(float(row["Close"]), 2),
                    "low": round(float(row["Low"]), 2) if pd.notna(row.get("Low")) else round(float(row["Close"]), 2),
                    "close": round(float(row["Close"]), 2),
                })
            intra_bars[sym] = recent_bars
        else:
            cur_price = float(close_s.iloc[-1])
            day_open = float(df["Open"].iloc[-1])
            ret_1h = 0.0
            intraday_ret = ((cur_price / day_open) - 1) * 100 if day_open > 0 else 0.0
            intra_rsi = 50.0
            intra_bars[sym] = []

        adj_close = close_s.copy()
        adj_close.iloc[-1] = cur_price

        sma5_s = adj_close.rolling(5).mean()
        sma25_s = adj_close.rolling(25).mean()
        sma75_s = adj_close.rolling(75).mean() if len(df) >= 75 else sma25_s
        sma5 = float(sma5_s.iloc[-1])
        sma25 = float(sma25_s.iloc[-1])
        sma75 = float(sma75_s.iloc[-1])
        std20 = float(adj_close.rolling(20).std().iloc[-1])
        sma20 = float(adj_close.rolling(20).mean().iloc[-1])

        ema12 = adj_close.ewm(span=12, adjust=False).mean()
        ema26 = adj_close.ewm(span=26, adjust=False).mean()
        macd = ema12 - ema26
        macd_hist_s = macd - macd.ewm(span=9, adjust=False).mean()
        macd_hist = float(macd_hist_s.iloc[-1])
        macd_hist_prev = float(macd_hist_s.iloc[-2]) if len(macd_hist_s) >= 2 else macd_hist
        macd_hist_chg = round(macd_hist - macd_hist_prev, 3)

        if macd_hist_prev <= 0 < macd_hist:
            macd_signal = "bull_cross"
        elif macd_hist_prev >= 0 > macd_hist:
            macd_signal = "bear_cross"
        elif macd_hist > macd_hist_prev:
            macd_signal = "rising"
        else:
            macd_signal = "falling"

        rsi14, rsi14_prev = _calc_rsi_last_two(adj_close, 14)
        rsi14_chg = round(rsi14 - rsi14_prev, 1)

        sma5_prev = float(sma5_s.iloc[-2]) if len(sma5_s) >= 2 and pd.notna(sma5_s.iloc[-2]) else sma5
        sma25_prev = float(sma25_s.iloc[-2]) if len(sma25_s) >= 2 and pd.notna(sma25_s.iloc[-2]) else sma25
        if sma5_prev <= sma25_prev and sma5 > sma25:
            ma_cross = "golden_cross"
        elif sma5_prev >= sma25_prev and sma5 < sma25:
            ma_cross = "dead_cross"
        elif sma5 > sma25:
            ma_cross = "bull_align"
        else:
            ma_cross = "bear_align"

        vol_avg20 = float(vol_s.tail(20).mean()) or 1.0
        high_6m = float(adj_close.max())

        metrics[sym] = {
            "date": str(df.index[-1].date()),
            "open": round(day_open, 2),
            "close": round(cur_price, 2),
            "price": round(cur_price, 2),
            "intraday_ret": round(float(intraday_ret), 2),
            "ret_1h": round(float(ret_1h), 2),
            "ret_1d": round(float(adj_close.pct_change(1).iloc[-1] * 100), 2),
            "ret_5d": round(float(adj_close.pct_change(5).iloc[-1] * 100), 2),
            "ret_20d": round(float(adj_close.pct_change(20).iloc[-1] * 100), 2),
            "rsi14": rsi14,
            "rsi14_chg": rsi14_chg,
            "intra_rsi14": intra_rsi,
            "sma5_diff": round((cur_price / sma5 - 1) * 100, 2),
            "sma25_diff": round((cur_price / sma25 - 1) * 100, 2),
            "sma75_diff": round((cur_price / sma75 - 1) * 100, 2),
            "ma_cross": ma_cross,
            "macd_hist": round(macd_hist, 3),
            "macd_hist_chg": macd_hist_chg,
            "macd_signal": macd_signal,
            "bb_z": round((cur_price - sma20) / std20, 2) if std20 > 0 else 0.0,
            "vol_ratio": round(float(vol_s.iloc[-1]) / vol_avg20, 2),
            "dist_high": round((cur_price / high_6m - 1) * 100, 2),
        }

    vix_close = metrics.get("^VIX", {}).get("price", 20.0)
    bench_info = metrics.get(benchmark, {})
    stock_metrics = {t: metrics[t] for t in tickers if t in metrics}

    # センチメントAI用: 市場全体の過熱度（ブレッドス）
    if stock_metrics:
        adv = sum(1 for d in stock_metrics.values() if d["intraday_ret"] > 0)
        adv_pct = round(adv / len(stock_metrics) * 100, 1)
        avg_intra = round(sum(d["intraday_ret"] for d in stock_metrics.values()) / len(stock_metrics), 2)
        high_vol_cnt = sum(1 for d in stock_metrics.values() if d["vol_ratio"] >= 1.5)
    else:
        adv_pct, avg_intra, high_vol_cnt = 50.0, 0.0, 0

    if adv_pct >= 70:
        mood = "risk_on_euphoria"
    elif adv_pct <= 30:
        mood = "risk_off_fear"
    else:
        mood = "mixed"

    market_breadth = {
        "advancing_pct": adv_pct,
        "avg_intraday_ret": avg_intra,
        "high_volume_stocks": high_vol_cnt,
        "vix": vix_close,
        "mood": mood,
    }

    print(
        f"[data] Ready: {len(stock_metrics)} tickers | market_open={is_market_open} | latest_bar={latest_bar_str} | breadth={adv_pct}%",
        flush=True,
    )
    return {
        "benchmark": benchmark,
        "benchmark_data": bench_info,
        "vix": vix_close,
        "market_breadth": market_breadth,
        "is_market_open": is_market_open,
        "latest_bar": latest_bar_str,
        "fetched_utc": now_utc.isoformat(),
        "stocks": stock_metrics,
        "intra_bars": intra_bars,
    }


def _fetch_single_news(ticker: str, market: str, hl: str, gl: str, ceid: str, now_ts: float) -> tuple[str, list[dict]]:
    items: list[dict] = []
    seen: set[str] = set()
    try:
        q = f"{ticker.replace('.T', '')} 株" if market == "JP" else f"{ticker} stock"
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}+when:2d&hl={hl}&gl={gl}&ceid={ceid}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=6) as res:
            feed = feedparser.parse(res.read())
        for entry in feed.entries[:8]:
            title = getattr(entry, "title", "").strip()
            if not title or title in seen:
                continue
            seen.add(title)
            pub_struct = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
            if pub_struct:
                pub_ts = timegm(pub_struct)
                age_hours = max(0.0, round((now_ts - pub_ts) / 3600.0, 1))
            else:
                age_hours = 24.0
            items.append({
                "title": title,
                "age_hours": age_hours,
                "is_new": age_hours <= 2.5,
            })
    except Exception:
        pass
    items.sort(key=lambda x: x["age_hours"])
    return ticker, items[:5]


def fetch_news_bundle(tickers: list[str], market: str) -> dict[str, dict]:
    """Google News RSSから並列＆タイムアウト付きで鮮度(経過時間/NEWフラグ)付きニュースを取得"""
    print(f"[data] Fetching fresh news for {len(tickers)} tickers...", flush=True)
    news_map: dict[str, dict] = {}
    hl, gl, ceid = ("ja", "JP", "JP:ja") if market == "JP" else ("en-US", "US", "US:en")
    now_ts = datetime.now(timezone.utc).timestamp()

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(_fetch_single_news, t, market, hl, gl, ceid, now_ts) for t in tickers]
        for fut in as_completed(futures, timeout=45):
            try:
                t, items = fut.result(timeout=8)
                if items:
                    new_2h = sum(1 for x in items if x["age_hours"] <= 2.5)
                    recent_6h = sum(1 for x in items if x["age_hours"] <= 6.0)
                    formatted = [
                        f"[{'NEW ' if x['is_new'] else ''}{x['age_hours']}h前] {x['title']}"
                        for x in items
                    ]
                    news_map[t] = {
                        "new_2h_count": new_2h,
                        "recent_6h_count": recent_6h,
                        "total_count": len(items),
                        "headlines": formatted,
                    }
            except Exception:
                pass

    new_total = sum(v["new_2h_count"] for v in news_map.values())
    print(f"[data] News ready: {len(news_map)} tickers (breaking <=2.5h: {new_total})", flush=True)
    return news_map

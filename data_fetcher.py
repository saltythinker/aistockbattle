from __future__ import annotations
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


def _calc_rsi(series: pd.Series, period: int = 14) -> float:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    val = rsi.iloc[-1]
    return round(float(val), 1) if pd.notna(val) else 50.0


def fetch_market_snapshot(tickers: list[str], benchmark: str, market_tz: str) -> dict:
    """日足テクニカル + 場中15分足のリアルタイム現在値を統合取得"""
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

    # ベンチマークの15分足最終更新時刻から「今まさに市場が開いているか」を判定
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
        # 15分足の遅延や昼休み（日本株）を考慮し、当日かつ直近120分以内に更新があれば取引日・場中とみなす
        if last_local.date() == today_local and age_minutes <= 120:
            is_market_open = True

    metrics: dict[str, dict] = {}
    for sym in all_symbols:
        df = _extract_ticker_df(raw_daily, sym, single)
        if len(df) < 30:
            continue
        close_s = df["Close"]
        vol_s = df["Volume"]

        intra_df = _extract_ticker_df(raw_intra, sym, single)
        if not intra_df.empty:
            cur_price = float(intra_df["Close"].iloc[-1])
            # 直近1時間（15分足×4本前）からの変化率
            ref_1h = float(intra_df["Close"].iloc[-5]) if len(intra_df) >= 5 else float(intra_df["Close"].iloc[0])
            ret_1h = ((cur_price / ref_1h) - 1) * 100 if ref_1h > 0 else 0.0
            # 当日寄り付きからの日中変化率
            intra_local_dates = intra_df.index.tz_convert(tz).date if intra_df.index.tzinfo else intra_df.index.date
            today_bars = intra_df[intra_local_dates == intra_local_dates[-1]]
            day_open = float(today_bars["Open"].iloc[0]) if not today_bars.empty else float(df["Open"].iloc[-1])
            intraday_ret = ((cur_price / day_open) - 1) * 100 if day_open > 0 else 0.0
        else:
            cur_price = float(close_s.iloc[-1])
            day_open = float(df["Open"].iloc[-1])
            ret_1h = 0.0
            intraday_ret = ((cur_price / day_open) - 1) * 100 if day_open > 0 else 0.0

        # 最新現在値を日足終値に反映してテクニカルを算出
        adj_close = close_s.copy()
        adj_close.iloc[-1] = cur_price

        sma5 = adj_close.rolling(5).mean().iloc[-1]
        sma25 = adj_close.rolling(25).mean().iloc[-1]
        sma75 = adj_close.rolling(75).mean().iloc[-1] if len(df) >= 75 else sma25
        std20 = adj_close.rolling(20).std().iloc[-1]
        sma20 = adj_close.rolling(20).mean().iloc[-1]

        ema12 = adj_close.ewm(span=12, adjust=False).mean()
        ema26 = adj_close.ewm(span=26, adjust=False).mean()
        macd = ema12 - ema26
        macd_hist = (macd - macd.ewm(span=9, adjust=False).mean()).iloc[-1]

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
            "rsi14": _calc_rsi(adj_close, 14),
            "sma5_diff": round((cur_price / sma5 - 1) * 100, 2),
            "sma25_diff": round((cur_price / sma25 - 1) * 100, 2),
            "sma75_diff": round((cur_price / sma75 - 1) * 100, 2),
            "macd_hist": round(float(macd_hist), 3),
            "bb_z": round((cur_price - sma20) / std20, 2) if std20 > 0 else 0.0,
            "vol_ratio": round(float(vol_s.iloc[-1]) / vol_avg20, 2),
            "dist_high": round((cur_price / high_6m - 1) * 100, 2),
        }

    vix_close = metrics.get("^VIX", {}).get("price", 20.0)
    bench_info = metrics.get(benchmark, {})
    stock_metrics = {t: metrics[t] for t in tickers if t in metrics}
    print(
        f"[data] Ready: {len(stock_metrics)} tickers | market_open={is_market_open} | latest_bar={latest_bar_str}",
        flush=True,
    )
    return {
        "benchmark": benchmark,
        "benchmark_data": bench_info,
        "vix": vix_close,
        "is_market_open": is_market_open,
        "latest_bar": latest_bar_str,
        "stocks": stock_metrics,
    }


def _fetch_single_news(ticker: str, market: str, hl: str, gl: str, ceid: str) -> tuple[str, list[str]]:
    titles: list[str] = []
    try:
        q = f"{ticker.replace('.T', '')} 株" if market == "JP" else f"{ticker} stock"
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}+when:2d&hl={hl}&gl={gl}&ceid={ceid}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=6) as res:
            feed = feedparser.parse(res.read())
        for entry in feed.entries[:5]:
            title = getattr(entry, "title", "").strip()
            if title and title not in titles:
                titles.append(title)
    except Exception:
        pass
    return ticker, titles[:5]


def fetch_news_bundle(tickers: list[str], market: str) -> dict[str, list[str]]:
    """Google News RSSから並列＆タイムアウト付きで直近ヘッドラインを取得"""
    print(f"[data] Fetching news for {len(tickers)} tickers...", flush=True)
    news_map: dict[str, list[str]] = {}
    hl, gl, ceid = ("ja", "JP", "JP:ja") if market == "JP" else ("en-US", "US", "US:en")

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(_fetch_single_news, t, market, hl, gl, ceid) for t in tickers]
        for fut in as_completed(futures, timeout=45):
            try:
                t, titles = fut.result(timeout=8)
                if titles:
                    news_map[t] = titles
            except Exception:
                pass

    print(f"[data] News ready: {len(news_map)} tickers", flush=True)
    return news_map

from __future__ import annotations
import urllib.parse
import feedparser
import numpy as np
import pandas as pd
import yfinance as yf


def _extract_ticker_df(raw: pd.DataFrame, ticker: str, single: bool) -> pd.DataFrame:
    if single:
        df = raw.copy()
    else:
        if ticker not in raw.columns.get_level_values(0):
            return pd.DataFrame()
        df = raw[ticker].copy()
    return df.dropna(subset=["Close", "Open"])


def _calc_rsi(series: pd.Series, period: int = 14) -> float:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    val = rsi.iloc[-1]
    return round(float(val), 1) if pd.notna(val) else 50.0


def fetch_market_snapshot(tickers: list[str], benchmark: str) -> dict:
    all_symbols = list(dict.fromkeys(tickers + [benchmark, "^VIX"]))
    raw = yf.download(
        all_symbols,
        period="6mo",
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        threads=True,
        progress=False,
    )
    single = len(all_symbols) == 1

    metrics: dict[str, dict] = {}
    for sym in all_symbols:
        df = _extract_ticker_df(raw, sym, single)
        if len(df) < 30:
            continue
        close = df["Close"]
        vol = df["Volume"]

        sma5 = close.rolling(5).mean().iloc[-1]
        sma25 = close.rolling(25).mean().iloc[-1]
        sma75 = close.rolling(75).mean().iloc[-1] if len(df) >= 75 else sma25
        std20 = close.rolling(20).std().iloc[-1]
        sma20 = close.rolling(20).mean().iloc[-1]

        ema12 = close.ewm(span=12, adjust=False).mean()
        ema26 = close.ewm(span=26, adjust=False).mean()
        macd = ema12 - ema26
        macd_hist = (macd - macd.ewm(span=9, adjust=False).mean()).iloc[-1]

        last_close = float(close.iloc[-1])
        last_open = float(df["Open"].iloc[-1])
        vol_avg20 = float(vol.tail(20).mean()) or 1.0
        high_6m = float(close.max())

        metrics[sym] = {
            "date": str(df.index[-1].date()),
            "open": round(last_open, 2),
            "close": round(last_close, 2),
            "ret_1d": round(float(close.pct_change(1).iloc[-1] * 100), 2),
            "ret_5d": round(float(close.pct_change(5).iloc[-1] * 100), 2),
            "ret_20d": round(float(close.pct_change(20).iloc[-1] * 100), 2),
            "rsi14": _calc_rsi(close, 14),
            "sma5_diff": round((last_close / sma5 - 1) * 100, 2),
            "sma25_diff": round((last_close / sma25 - 1) * 100, 2),
            "sma75_diff": round((last_close / sma75 - 1) * 100, 2),
            "macd_hist": round(float(macd_hist), 3),
            "bb_z": round((last_close - sma20) / std20, 2) if std20 > 0 else 0.0,
            "vol_ratio": round(float(vol.iloc[-1]) / vol_avg20, 2),
            "dist_high": round((last_close / high_6m - 1) * 100, 2),
        }

    vix_close = metrics.get("^VIX", {}).get("close", 20.0)
    bench_info = metrics.get(benchmark, {})
    stock_metrics = {t: metrics[t] for t in tickers if t in metrics}
    return {
        "benchmark": benchmark,
        "benchmark_data": bench_info,
        "vix": vix_close,
        "stocks": stock_metrics,
    }


def fetch_news_bundle(tickers: list[str], market: str) -> dict[str, list[str]]:
    """yfinanceニュース + Google News RSSから直近ヘッドラインを取得"""
    news_map: dict[str, list[str]] = {}
    hl, gl, ceid = ("ja", "JP", "JP:ja") if market == "JP" else ("en-US", "US", "US:en")

    for t in tickers:
        titles: list[str] = []
        try:
            for item in (yf.Ticker(t).news or [])[:3]:
                content = item.get("content", item)
                title = content.get("title")
                if title:
                    titles.append(title.strip())
        except Exception:
            pass

        try:
            q = f"{t.replace('.T', '')} 株" if market == "JP" else f"{t} stock"
            url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}+when:2d&hl={hl}&gl={gl}&ceid={ceid}"
            feed = feedparser.parse(url)
            for entry in feed.entries[:4]:
                if entry.title not in titles:
                    titles.append(entry.title.strip())
        except Exception:
            pass

        if titles:
            news_map[t] = titles[:5]
    return news_map

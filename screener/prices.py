"""Latest prices and trading liquidity from Yahoo Finance, in batches.

Only batch history downloads are used. The old screener also called Yahoo's per-company
"info" endpoint thousands of times, which is what got it throttled partway through.
"""
from __future__ import annotations

import logging
import time

import pandas as pd

log = logging.getLogger(__name__)


def _download(tickers: list[str], period: str) -> pd.DataFrame:
    import yfinance as yf

    data = yf.download(tickers, period=period, interval="1d", auto_adjust=False, progress=False,
                       threads=True, group_by="column")
    if data is None or data.empty:
        return pd.DataFrame()
    if not isinstance(data.columns, pd.MultiIndex):  # a single ticker comes back flat
        data.columns = pd.MultiIndex.from_product([data.columns, tickers])
    return data


def _summarize(data: pd.DataFrame, tickers: list[str]) -> list[dict]:
    rows = []
    if data.empty:
        return rows
    close, volume = data["Close"], data["Volume"]
    recent_days = close.index[-63:]  # the market's trading days in the window, across all tickers
    for t in tickers:
        if t not in close.columns:
            continue
        c = close[t].dropna()
        if c.empty:
            continue
        v = volume[t].reindex(c.index).fillna(0)
        dollar_volume = (c * v).tail(63)
        traded = volume[t].reindex(recent_days).fillna(0) > 0
        rows.append({
            "ticker": t,
            "price": float(c.iloc[-1]),
            "price_date": c.index[-1].strftime("%Y-%m-%d"),
            "avg_dollar_volume_kusd": float(dollar_volume.mean()) / 1000.0,
            "share_of_days_traded": float(traded.mean()) if len(traded) else float("nan"),
        })
    return rows


def fetch_prices(tickers: list[str], period: str = "3mo", chunk: int = 200, pause: float = 1.0) -> pd.DataFrame:
    """Last close, its date, and 3-month average daily dollar volume for each ticker that Yahoo knows."""
    tickers = sorted(set(tickers))
    rows: list[dict] = []
    for i in range(0, len(tickers), chunk):
        batch = tickers[i:i + chunk]
        for attempt in range(3):
            try:
                rows += _summarize(_download(batch, period), batch)
                break
            except Exception as e:  # noqa: BLE001  yfinance raises many types
                log.warning("Price batch %d failed (attempt %d): %s", i // chunk, attempt + 1, e)
                time.sleep(5 * (attempt + 1))
        time.sleep(pause)
    got = {r["ticker"] for r in rows}
    missing = [t for t in tickers if t not in got]
    if missing:  # one slower retry pass in small batches
        for i in range(0, len(missing), 25):
            batch = missing[i:i + 25]
            try:
                rows += _summarize(_download(batch, period), batch)
            except Exception as e:  # noqa: BLE001
                log.warning("Retry batch failed: %s", e)
            time.sleep(pause)
    out = pd.DataFrame(rows, columns=["ticker", "price", "price_date", "avg_dollar_volume_kusd", "share_of_days_traded"])
    log.info("Prices: %d of %d tickers", len(out), len(tickers))
    return out.drop_duplicates("ticker").reset_index(drop=True)

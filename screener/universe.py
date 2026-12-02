"""Which companies to screen: exchange-listed US common stocks, mapped to SEC CIK numbers.

Listings come from Nasdaq Trader's public symbol directory, which covers Nasdaq, NYSE,
NYSE American and the other US exchanges and flags ETFs, test issues, and Nasdaq
companies that are delinquent or bankrupt. The SEC's ticker file supplies each
company's CIK, the key for its financial statements.
"""
from __future__ import annotations

import io
import re

import pandas as pd

from .http import CACHE_DIR, cache_is_fresh, get, sec_json

NASDAQ_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"

EXCHANGE_CODES = {"N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX"}
COMMON = re.compile(r"common stock|common shares|ordinary shares|capital stock|class [a-c] shares", re.I)
NOT_COMMON = re.compile(
    r"warrant|\bunits?\b|\brights?\b|preferred|depositary|\bnotes?\b|debenture|\bbonds?\b|"
    r"subordinated|perpetual|%|beneficial interest|limited partner|partnership|\bfund\b|\betn\b|"
    r"exchange[- ]traded|acquisition corp",
    re.I,
)
HEALTHY_NASDAQ_STATUS = {"N", ""}  # D, E, Q, G, H, J, K mean deficient, delinquent, or bankrupt


def _read_pipe_file(url: str, name: str) -> pd.DataFrame:
    path = CACHE_DIR / "listings" / name
    if not cache_is_fresh(path, 1):
        data = get(url, min_interval=0.5)
        if data is None:
            raise RuntimeError(f"Nasdaq Trader file missing: {url}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("File Creation Time")]
    return pd.read_csv(io.StringIO("\n".join(lines)), sep="|", dtype=str, keep_default_na=False)


def load_listings() -> pd.DataFrame:
    """All exchange-listed common stocks: ticker (Yahoo/SEC style), name, exchange, Nasdaq status."""
    nas = _read_pipe_file(NASDAQ_URL, "nasdaqlisted.txt")
    nas = pd.DataFrame({
        "ticker": nas["Symbol"],
        "security_name": nas["Security Name"],
        "exchange": "Nasdaq",
        "etf": nas["ETF"],
        "test_issue": nas["Test Issue"],
        "financial_status": nas["Financial Status"],
    })
    oth = _read_pipe_file(OTHER_URL, "otherlisted.txt")
    oth = pd.DataFrame({
        "ticker": oth["ACT Symbol"],
        "security_name": oth["Security Name"],
        "exchange": oth["Exchange"].map(EXCHANGE_CODES).fillna(oth["Exchange"]),
        "etf": oth["ETF"],
        "test_issue": oth["Test Issue"],
        "financial_status": "",
    })
    df = pd.concat([nas, oth], ignore_index=True)
    df = df[(df["etf"] != "Y") & (df["test_issue"] != "Y")]
    df = df[~df["ticker"].str.contains(r"[\$\^=]", regex=True)]
    df = df[df["security_name"].str.contains(COMMON) & ~df["security_name"].str.contains(NOT_COMMON)]
    df["ticker"] = df["ticker"].str.replace(".", "-", regex=False).str.upper()
    df["listing_ok"] = df["financial_status"].isin(HEALTHY_NASDAQ_STATUS)
    return df.drop(columns=["etf", "test_issue"]).drop_duplicates("ticker").reset_index(drop=True)


def load_sec_tickers() -> pd.DataFrame:
    obj = sec_json(SEC_TICKERS_URL, CACHE_DIR / "sec" / "company_tickers_exchange.json.gz", max_age_days=7)
    df = pd.DataFrame(obj["data"], columns=obj["fields"])
    df["ticker"] = df["ticker"].str.upper()
    return df.rename(columns={"name": "sec_name", "exchange": "sec_exchange"})


def build_universe(exchanges: list[str]) -> pd.DataFrame:
    """Listed common stocks on the chosen exchanges that file with the SEC, one row per ticker."""
    listings = load_listings()
    listings = listings[listings["exchange"].isin(exchanges)]
    sec = load_sec_tickers()
    df = listings.merge(sec[["ticker", "cik", "sec_name"]], on="ticker", how="inner")
    df["cik"] = df["cik"].astype(int)
    return df.reset_index(drop=True)

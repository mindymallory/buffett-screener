"""Track record: how every pick has done since it was picked, against small caps and the S&P 500.

Returns use Yahoo's dividend-adjusted closes, so they are total returns. Entry is the close
on the shortlist's price date. Annualized figures appear only for picks held six months
or more; shorter holds are too noisy to annualize.
"""
from __future__ import annotations

import csv
import datetime as dt
import logging
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)
BENCHMARKS = {"IWM": "small caps (IWM)", "SPY": "S&P 500 (SPY)"}


def _adj_closes(tickers: list[str], start: dt.date) -> pd.DataFrame:
    import yfinance as yf

    data = yf.download(sorted(set(tickers)), start=(start - dt.timedelta(days=10)).isoformat(),
                       auto_adjust=False, progress=False, threads=True, group_by="column")
    if data is None or data.empty:
        return pd.DataFrame()
    adj = data["Adj Close"]
    if isinstance(adj, pd.Series):
        adj = adj.to_frame(tickers[0])
    return adj


def _total_return(series: pd.Series, entry: pd.Timestamp) -> tuple[float, pd.Timestamp | None]:
    s = series.dropna()
    before = s[s.index <= entry]
    if before.empty or s.empty:
        return float("nan"), None
    return float(s.iloc[-1] / before.iloc[-1] - 1), s.index[-1]


def _annualize(r: float, days: int) -> float:
    if pd.isna(r) or days < 182:
        return float("nan")
    return (1 + r) ** (365.0 / days) - 1


def compute(ledger: list[dict], prices: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for p in ledger:
        entry = pd.Timestamp(p["price_date"])
        r, last = (_total_return(prices[p["ticker"]], entry) if p["ticker"] in prices.columns
                   else (float("nan"), None))
        bench = {b: _total_return(prices[b], entry)[0] if b in prices.columns else float("nan") for b in BENCHMARKS}
        days = (last - entry).days if last is not None else 0
        rows.append({**p, "return": r, "iwm": bench["IWM"], "spy": bench["SPY"], "days": days,
                     "annualized": _annualize(r, days), "as_of": last.date().isoformat() if last is not None else ""})
    return pd.DataFrame(rows)


def _p(x) -> str:
    return "n/a" if pd.isna(x) else f"{x:+.0%}"


def to_markdown(perf: pd.DataFrame, today: dt.date) -> str:
    if perf.empty:
        return ""
    priced = perf.dropna(subset=["return"])
    held_year = priced[priced["days"] >= 365]
    lines = [f"As of {today.isoformat()}. Total returns with dividends; entry at the close on each shortlist's price date.", ""]
    if len(priced):
        beat = (priced["return"] > priced["iwm"]).mean()
        lines += [
            "| | Picks | Average return | Small caps (IWM) same windows | Beat IWM |",
            "|---|---|---|---|---|",
            f"| All picks | {len(priced)} | {_p(priced['return'].mean())} | {_p(priced['iwm'].mean())} | {beat:.0%} |",
        ]
        if len(held_year):
            lines.append(f"| Held a year or more | {len(held_year)} | {_p(held_year['return'].mean())} | "
                         f"{_p(held_year['iwm'].mean())} | {(held_year['return'] > held_year['iwm']).mean():.0%} |")
        if "verdict" in priced.columns:
            for label in ("fat pitch", "worth a look", "pass for now"):
                sub = priced[priced["verdict"] == label]
                if len(sub):
                    lines.append(f"| Judged \"{label}\" | {len(sub)} | {_p(sub['return'].mean())} | "
                                 f"{_p(sub['iwm'].mean())} | {(sub['return'] > sub['iwm']).mean():.0%} |")
        lines.append("")
        ann = priced["annualized"].dropna()
        lines.append(f"**The 50%-a-year test:** {len(ann)} picks have been held six months or more"
                     + (f"; their average annualized return is {_p(ann.mean())}." if len(ann) else "; too early to tell."))
        lines.append("")
    missing = perf[perf["return"].isna()]
    lines += ["| Month | Rank | Ticker | Company | Return | IWM | SPY | Annualized |", "|---|---|---|---|---|---|---|---|"]
    for _, r in perf.sort_values(["month", "rank"], ascending=[False, True]).iterrows():
        lines.append(f"| {r['month']} | {r['rank']} | {r['ticker']} | {r['company']} | {_p(r['return'])} | "
                     f"{_p(r['iwm'])} | {_p(r['spy'])} | {_p(r['annualized'])} |")
    if len(missing):
        lines += ["", "No current price for: " + ", ".join(sorted(missing["ticker"])) +
                  ". Usually an acquisition, merger, or ticker change; check by hand, because leaving these out can flatter or hurt the record."]
    return "\n".join(lines) + "\n"


def update(root: Path, today: dt.date | None = None) -> Path | None:
    """Recompute picks/performance.md from picks/ledger.csv. Returns None when there are no picks yet."""
    today = today or dt.date.today()
    path = root / "picks" / "ledger.csv"
    if not path.exists():
        return None
    with path.open(newline="", encoding="utf-8") as f:
        ledger = list(csv.DictReader(f))
    if not ledger:
        return None
    start = min(dt.date.fromisoformat(p["price_date"]) for p in ledger)
    prices = _adj_closes([p["ticker"] for p in ledger] + list(BENCHMARKS), start)
    out = root / "picks" / "performance.md"
    out.write_text(to_markdown(compute(ledger, prices), today), encoding="utf-8")
    log.info("Track record updated for %d picks", len(ledger))
    return out

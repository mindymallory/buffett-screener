"""How many companies each gate removes, and what a lower trading-volume bar would change.

    python -m screener.gate_report

Runs one screen with no volume bar, then applies the real settings in memory, so every
company that passes the other gates also gets its industry and red-flag checks.
"""
from __future__ import annotations

import copy
import datetime as dt

import pandas as pd

from . import score
from .run_monthly import load_config, load_env, screen, setup_logging

BARS_KUSD = [200, 100, 50, 25, 0]


def _rescore(eligible: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    drop = [c for c in eligible.columns if c.startswith(("pct_", "score_"))] + ["coverage", "rank"]
    return score.shortlist(score.score(eligible.drop(columns=drop, errors="ignore"), cfg["weights"]), cfg)


def main() -> None:
    today = dt.date.today()
    setup_logging(today)
    load_env()
    cfg = load_config()
    bar = cfg["universe"]["min_avg_dollar_volume_kusd"]
    loose = copy.deepcopy(cfg)
    loose["universe"]["min_avg_dollar_volume_kusd"] = 0
    res = screen(loose, today)
    df = res["screened"]

    checks = score.gate_checks(df, cfg, today)
    fails = pd.DataFrame({label: mask for label, mask in checks})
    out = [f"# Gate report, {today.isoformat()}", "", f"{len(df):,} companies with SEC financials and a listing.", "",
           "| Gate | Companies failing | Failing only this gate |", "|---|---|---|"]
    for label in fails.columns:
        others = fails.drop(columns=[label]).any(axis=1)
        out.append(f"| {label} | {int(fails[label].sum()):,} | {int((fails[label] & ~others).sum()):,} |")

    liq = fails["too thinly traded"] & ~fails.drop(columns=["too thinly traded"]).any(axis=1)
    only = df[liq].copy()
    only["after_industry_checks"] = df.loc[only.index, "fail_reason"].replace("", "eligible")
    out += ["", f"## Stopped only by the ${bar}k-a-day volume bar: {len(only)}", ""]
    if len(only):
        bins = pd.cut(only["avg_dollar_volume_kusd"], [-1, 25, 50, 100, bar],
                      labels=["under $25k", "$25k to $50k", "$50k to $100k", f"$100k to ${bar}k"])
        out += ["| Daily trading | Companies |", "|---|---|"]
        out += [f"| {k} | {v} |" for k, v in bins.value_counts().sort_index().items()]
        out += ["", "| Ticker | Company | Market cap | Daily trading | Days traded | After industry checks |",
                "|---|---|---|---|---|---|"]
        for _, r in only.sort_values("avg_dollar_volume_kusd").iterrows():
            out.append(f"| {r['ticker']} | {r['company']} | ${r['market_cap'] / 1e6:,.0f}M | "
                       f"${r['avg_dollar_volume_kusd']:,.0f}k | {r.get('share_of_days_traded', float('nan')):.0%} | "
                       f"{r['after_industry_checks']} |")

    eligible0 = res["scored"]
    base, current = None, None
    out += ["", "## Effect of a lower bar on the shortlist", "",
            "| Volume bar | Eligible | New names in the top 25 (daily trading, days traded) |", "|---|---|---|"]
    for b in sorted(set(BARS_KUSD) | {bar}, reverse=True):
        el = eligible0[eligible0["avg_dollar_volume_kusd"] >= b]
        sl = _rescore(el, cfg)
        if b == bar:
            current = sl
        names = list(sl["ticker"])
        base = set(names) if base is None else base
        new = sl[~sl["ticker"].isin(base)]
        desc = ", ".join(f"{r['ticker']} (${r['avg_dollar_volume_kusd']:,.0f}k, {r.get('share_of_days_traded', float('nan')):.0%})"
                         for _, r in new.iterrows()) or "none"
        out.append(f"| ${b}k | {len(el)} | {desc} |")
    if current is not None:
        cap = cfg["universe"]["max_market_cap_musd"]
        out += ["", f"## Top 25 at current settings (market cap up to ${cap / 1000:,.0f}B, volume bar ${bar}k)", "",
                "| Rank | Ticker | Company | Market cap | Total score | Upside/yr | P/E |", "|---|---|---|---|---|---|---|"]
        for _, r in current.iterrows():
            out.append(f"| {int(r['rank'])} | {r['ticker']} | {r['company']} | ${r['market_cap'] / 1e9:,.1f}B | "
                       f"{r['score_total']:.0f} | {r['upside_3y']:.0%} | {r['pe']:.1f} |")
    print("\n".join(out))


if __name__ == "__main__":
    main()

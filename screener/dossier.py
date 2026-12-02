"""Write the month's outputs: scored tables, the shortlist index, and one dossier per company."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from .score import PILLARS

PILLAR_LABELS = {"moat": "Moat", "earnings": "Earnings power", "growth": "Growth",
                 "balance_sheet": "Balance sheet", "price": "Price"}


def _num(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return float("nan")
    return x


def money_m(x) -> str:
    x = _num(x)
    return "n/a" if math.isnan(x) else f"${x / 1e6:,.1f}M"


def pct(x, digits: int = 0) -> str:
    x = _num(x)
    return "n/a" if math.isnan(x) else f"{x:.{digits}%}"


def times(x) -> str:
    x = _num(x)
    return "n/a" if math.isnan(x) else f"{x:.1f}x"


def dollars(x) -> str:
    x = _num(x)
    return "n/a" if math.isnan(x) else f"${x:,.2f}"


def plain(x) -> str:
    x = _num(x)
    return "n/a" if math.isnan(x) else f"{x:,.0f}"


# metric -> (label, formatter, what it tells you)
METRICS = {
    "roic_med5": ("Return on capital, 5-yr median", pct, "After-tax operating profit per dollar of equity and debt"),
    "roic_min5": ("Return on capital, worst of last 5 yrs", pct, "Durability through bad years"),
    "gm_med5": ("Gross margin, 5-yr median", pct, "Pricing power"),
    "opm_cv10": ("Operating-margin variability, 10 yrs", lambda x: "n/a" if math.isnan(_num(x)) else f"{_num(x):.2f}",
                 "Standard deviation over mean; lower is steadier"),
    "margin_trend": ("Operating-margin change vs 5 yrs ago", lambda x: "n/a" if math.isnan(_num(x)) else f"{_num(x) * 100:+.1f} pts",
                     "Widening margins suggest pricing power"),
    "loss_years10": ("Loss years in the last 10", plain, "Buffett wanted none"),
    "fcf_conversion5": ("Owner cash flow / net income, 5 yrs", pct, "Are the earnings real cash, after stock pay?"),
    "capex_intensity5": ("Capital spending / operating cash flow, 5 yrs", pct, "How much cash the business eats to grow"),
    "rev_cagr5": ("Revenue growth, 5-yr annual rate", pct, ""),
    "eps_cagr5": ("Earnings per share growth, 5-yr annual rate", pct, "Smoothed with three-year averages"),
    "bvps_cagr5": ("Book value per share growth, 5-yr annual rate", pct, "Buffett's own yardstick"),
    "rore5": ("Return on retained earnings, 5 yrs", pct, "EPS gained per dollar kept rather than paid out"),
    "net_debt_to_oe": ("Net debt / owner earnings", lambda x: "none (net cash)" if _num(x) == 0 else times(x),
                       "Years of owner earnings to repay debt"),
    "debt_to_equity": ("Debt / equity", times, ""),
    "interest_coverage": ("Operating income / interest", times, "100x means no meaningful interest"),
    "current_ratio": ("Current assets / current liabilities", times, ""),
    "share_change5": ("Change in diluted shares, 5 yrs", pct, "Negative means buybacks"),
    "oe_yield": ("Owner earnings / enterprise value", pct, "Cash yield on the whole business"),
    "ebit_yield": ("Operating income / enterprise value", pct, ""),
    "upside_3y": ("Upside if things go right, per year", pct, "See the note at the end"),
}


def _md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(str(v) for v in r.values) + " |")
    return "\n".join(lines)


def history_markdown(hist: pd.DataFrame) -> str:
    if hist is None or hist.empty:
        return "_No annual history available._"
    t = hist.copy()
    for c in ["Revenue", "Operating income", "Net income", "Owner cash flow", "Debt", "Cash", "Equity"]:
        t[c] = t[c].map(lambda x: "n/a" if pd.isna(x) else f"{x:,.1f}")
    for c in ["Op margin", "ROIC"]:
        t[c] = t[c].map(lambda x: "n/a" if pd.isna(x) else f"{x:.0%}")
    t["EPS (diluted)"] = t["EPS (diluted)"].map(lambda x: "n/a" if pd.isna(x) else f"{x:.2f}")
    t["Diluted shares (M)"] = t["Diluted shares (M)"].map(lambda x: "n/a" if pd.isna(x) else f"{x:,.1f}")
    t["Fiscal year end"] = t["Fiscal year end"].fillna("")
    return _md_table(t.reset_index(drop=True))


def dossier_markdown(r: pd.Series, hist: pd.DataFrame, ttm: dict, excerpt: str, excerpt_source: str,
                     n_eligible: int, cfg: dict, month: str) -> str:
    v = cfg["valuation"]
    lines = [
        f"# {r['company']} ({r['ticker']})",
        "",
        f"{r['exchange']} · {r.get('sic_description') or 'industry n/a'} "
        f"(SIC {'n/a' if pd.isna(r.get('sic')) else int(r['sic'])}) · "
        f"HQ {r.get('hq') or 'n/a'} · {r.get('category') or ''}",
        "",
        f"**Rank {int(r['rank'])} of {n_eligible} eligible companies in {month}.** Total score "
        f"{r['score_total']:.0f}/100. Market cap {money_m(r['market_cap'])} at ${r['price']:,.2f} "
        f"(close {r['price_date']}). Average daily trading {money_m(r['avg_dollar_volume_kusd'] * 1000)}. "
        f"P/E {times(r['pe'])}. Upside if things go right: **{pct(r['upside_3y'])} a year**. "
        f"Price at which that scenario returns 50% a year: **{dollars(r.get('price_for_50pct'))}**.",
        "",
        "## Scores (percentiles among this month's eligible companies)",
        "",
        "| " + " | ".join(PILLAR_LABELS.values()) + " | Total |",
        "|" + "---|" * (len(PILLAR_LABELS) + 1),
        "| " + " | ".join(f"{r[f'score_{p}']:.0f}" for p in PILLAR_LABELS) + f" | {r['score_total']:.0f} |",
        "",
        "## Key metrics",
        "",
        "| Pillar | Metric | Value | Percentile | Meaning |",
        "|---|---|---|---|---|",
    ]
    for pillar, ms in PILLARS.items():
        for metric, _, _, _ in ms:
            label, fmt, meaning = METRICS[metric]
            p = r.get(f"pct_{metric}")
            lines.append(f"| {PILLAR_LABELS[pillar]} | {label} | {fmt(r.get(metric))} | "
                         f"{'n/a' if pd.isna(p) else f'{p:.0f}'} | {meaning} |")
    lines += [
        "",
        f"## Ten-year record (fiscal years from SEC filings; $ millions except per share)",
        "",
        history_markdown(hist),
        "",
        "## Most recent figures",
        "",
    ]
    labels = {"revenue": "Revenue", "operating_income": "Operating income", "net_income": "Net income",
              "ocf": "Operating cash flow", "capex": "Capital spending", "eps_diluted": "Diluted EPS"}
    if ttm:
        for k, lab in labels.items():
            t = ttm.get(k)
            if t:
                val = f"${t['value']:.2f}" if k == "eps_diluted" else money_m(t["value"])
                lines.append(f"- {lab}: {val} ({t['basis']})")
    else:
        lines.append("- Trailing-twelve-month figures unavailable.")
    lines += [
        f"- Balance sheet as of {r.get('bs_as_of') or 'n/a'}: cash and short-term investments {money_m(r['cash'])}, "
        f"debt {money_m(r['debt'])}, equity {money_m(r['equity'])}.",
        f"- Shares outstanding used for market cap: {plain(_num(r['shares_now']) / 1e6)}M.",
        "",
        "## Red flags from the filing history",
        "",
    ]
    flags = r.get("flags") or []
    lines += [f"- {f}" for f in flags] if flags else ["- None found (former names, late filings, auditor changes, restatements, bankruptcy, headquarters)."]
    fixes = r.get("data_fixes")
    if isinstance(fixes, list) and fixes:
        lines += ["", "## Data corrections", "",
                  "Some SEC values looked mis-scaled (a filing entered thousands or millions as dollars). "
                  "The screener corrected or ignored them; check these years against the 10-K:", ""]
        lines += [f"- {f}" for f in fixes]
    lines += ["", "## Business, from the latest 10-K", "", f"Source: {excerpt_source}", ""]
    if excerpt:
        lines += ["> " + ln if ln.strip() else ">" for ln in excerpt.splitlines()]
    else:
        lines.append("_The business section could not be extracted; read the 10-K directly._")
    lines += [
        "",
        "## How the upside figure is built",
        "",
        f"Owner earnings of {money_m(r['owner_earnings'])} blend recent owner cash flow, meaning operating cash flow "
        f"less capital spending and stock-based pay ({money_m(r['owner_earnings_recent'])}), with earning power at the "
        f"ten-year typical cash margin "
        f"({money_m(r['owner_earnings_normal'])}). They grow {pct(r['growth_assumed'])} a year for "
        f"{v['horizon_years']} years (the company's own recent pace, capped at {pct(v['max_growth_assumed'])}). "
        f"The business is then valued at {v['fair_multiple']:.0f}x owner earnings, plus the cash generated along the way, "
        f"less today's net debt of {money_m(r['net_debt'])}. This is a scenario, not a forecast. "
        f"The same scenario returns 50% a year from a price of {dollars(r.get('price_for_50pct'))} a share.",
        "",
    ]
    return "\n".join(lines)


def shortlist_entry(r: pd.Series) -> dict:
    keep = lambda x: None if pd.isna(x) else (round(float(x), 4) if isinstance(x, float) else x)  # noqa: E731
    return {
        "rank": int(r["rank"]), "ticker": r["ticker"], "company": r["company"], "cik": int(r.name),
        "price": round(float(r["price"]), 2), "market_cap_musd": round(float(r["market_cap"]) / 1e6, 1),
        "score": round(float(r["score_total"]), 1),
        **{f"score_{p}": round(float(r[f"score_{p}"]), 1) for p in PILLAR_LABELS},
        "upside_3y": keep(r["upside_3y"]), "price_for_50pct": keep(r.get("price_for_50pct")),
        "pe": keep(r["pe"]), "roic_med5": keep(r["roic_med5"]),
        "rev_cagr5": keep(r["rev_cagr5"]), "eps_cagr5": keep(r["eps_cagr5"]),
        "net_debt_to_oe": keep(r["net_debt_to_oe"]), "oe_yield": keep(r["oe_yield"]),
        "sic": None if pd.isna(r.get("sic")) else int(r["sic"]), "industry": r.get("sic_description") or "",
        "hq": r.get("hq") or "", "flags": list(r.get("flags") or []),
        "data_fixes": list(r.get("data_fixes") or []) if isinstance(r.get("data_fixes"), list) else [],
        "dossier": f"{r['ticker']}.md",
    }


def write_outputs(root: Path, month: str, screened: pd.DataFrame, scored: pd.DataFrame, short: pd.DataFrame,
                  dossiers: dict[str, str], meta: dict) -> Path:
    res_dir = root / "results" / month
    res_dir.mkdir(parents=True, exist_ok=True)
    cols = ["ticker", "company", "exchange", "market_cap", "price", "avg_dollar_volume_kusd", "share_of_days_traded",
            "years_history", "revenue_last", "net_income_last", "profitable_last5", "fcf_sum5", "share_change5",
            "fail_reason", "all_fail_reasons"]
    screened[[c for c in cols if c in screened.columns]].sort_values("ticker").to_csv(res_dir / "screened.csv")
    scored.sort_values("score_total", ascending=False).drop(columns=["flags", "data_fixes"], errors="ignore").to_csv(
        res_dir / "eligible.csv", float_format="%.6g")

    sl_dir = root / "shortlists" / month
    sl_dir.mkdir(parents=True, exist_ok=True)
    for old in sl_dir.glob("*.md"):  # a rerun must not leave the previous run's dossiers behind
        old.unlink()
    for ticker, text in dossiers.items():
        (sl_dir / f"{ticker}.md").write_text(text, encoding="utf-8")
    payload = {"month": month, **meta, "candidates": [shortlist_entry(r) for _, r in short.iterrows()]}
    (sl_dir / "shortlist.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")

    lines = [
        f"# Shortlist for {month}",
        "",
        f"Screened {meta['universe_screened']:,} exchange-listed companies with SEC financials. "
        f"{meta['passed_basic_gates']:,} passed the quality and size gates, {meta['eligible']:,} remained after "
        f"industry and red-flag exclusions, and these {len(short)} scored highest with at least "
        f"{pct(meta['min_upside_3y'])} a year of upside if things go right. Prices as of {meta['price_date']}.",
        "",
        "| Rank | Company | Ticker | Industry | Market cap | Total | Moat | Earnings | Growth | Balance | Price | Upside/yr | 50%/yr below | P/E | Flags |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for _, r in short.iterrows():
        lines.append(
            f"| {int(r['rank'])} | [{r['company']}]({r['ticker']}.md) | {r['ticker']} | {r.get('sic_description') or ''} | "
            f"{money_m(r['market_cap'])} | {r['score_total']:.0f} | " +
            " | ".join(f"{r[f'score_{p}']:.0f}" for p in PILLAR_LABELS) +
            f" | {pct(r['upside_3y'])} | {dollars(r.get('price_for_50pct'))} | {times(r['pe'])} | {len(r.get('flags') or [])} |")
    lines += ["", "Full scored table: [results/" + month + "/eligible.csv](../../results/" + month + "/eligible.csv)."]
    (sl_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sl_dir

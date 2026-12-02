"""Gates, five-pillar scoring, and the shortlist.

Each metric becomes a percentile (0-100) within this month's eligible companies, flipped
where lower is better. A pillar is the weighted average of its metrics' percentiles; a
missing required metric counts as the 25th percentile, so thin data can't earn a top
score (the old screener skipped missing data, which let one company score 100 on
valuation alone). The total is the weighted average of the pillars.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

# metric, direction (+1 higher is better, -1 lower is better), weight within pillar, required
PILLARS: dict[str, list[tuple[str, int, float, bool]]] = {
    "moat": [("roic_med5", +1, 2.0, True), ("roic_min5", +1, 1.0, True), ("gm_med5", +1, 1.0, False),
             ("opm_cv10", -1, 1.0, True), ("margin_trend", +1, 0.5, False)],
    "earnings": [("loss_years10", -1, 1.0, True), ("fcf_conversion5", +1, 1.0, True),
                 ("capex_intensity5", -1, 1.0, True)],
    "growth": [("rev_cagr5", +1, 1.0, True), ("eps_cagr5", +1, 1.0, True), ("bvps_cagr5", +1, 0.5, False),
               ("rore5", +1, 1.0, False)],
    "balance_sheet": [("net_debt_to_oe", -1, 1.5, True), ("debt_to_equity", -1, 0.5, False),
                      ("interest_coverage", +1, 1.0, True), ("current_ratio", +1, 0.5, False),
                      ("share_change5", -1, 1.0, True)],
    "price": [("oe_yield", +1, 1.0, True), ("ebit_yield", +1, 1.0, True), ("upside_3y", +1, 2.0, True)],
}
MISSING_PERCENTILE = 25.0
REQUIRED = [m for ms in PILLARS.values() for m, _, _, req in ms if req]

FINANCIAL_SIC = range(6000, 6800)
BIOTECH_SIC = {2836, 8731}
PHARMA_SIC = 2834
BLANK_CHECK_SIC = 6770


def gate_checks(df: pd.DataFrame, cfg: dict, today: dt.date) -> list[tuple[str, pd.Series]]:
    """(reason, fails) for every gate that needs no SIC code, in the order they're reported."""
    u, q = cfg["universe"], cfg["quality_gates"]
    fy_end = pd.to_datetime(df["fy_end"], errors="coerce")
    stale_cutoff = pd.Timestamp(today) - pd.DateOffset(months=int(q["max_data_age_months"]))
    traded = df["share_of_days_traded"] if "share_of_days_traded" in df.columns else pd.Series(1.0, index=df.index)
    checks = [
        ("not listed in good standing", ~df["listing_ok"].astype(bool)),
        (f"fewer than {q['min_years_history']} years of SEC data", df["years_history"].fillna(0) < q["min_years_history"]),
        ("latest annual report too old", fy_end.isna() | (fy_end < stale_cutoff)),
        ("no recent price", df["price"].isna()),
        (f"price under ${u['min_price']:.0f}", df["price"] < u["min_price"]),
        ("market cap below range", df["market_cap"] < u["min_market_cap_musd"] * 1e6),
        ("market cap above range", df["market_cap"] > u["max_market_cap_musd"] * 1e6),
        ("too thinly traded", df["avg_dollar_volume_kusd"] < u["min_avg_dollar_volume_kusd"]),
        ("trades too rarely for a reliable price", traded < u.get("min_share_of_days_traded", 0.0)),
        (f"revenue under ${q['min_revenue_musd']}M", df["revenue_last"] < q["min_revenue_musd"] * 1e6),
        ("lost money in the latest year", (df["net_income_last"] <= 0) if q["require_profitable_latest_year"] else False),
        (f"profitable in fewer than {q['min_profitable_years_of_last5']} of the last 5 years",
         df["profitable_last5"].fillna(0) < q["min_profitable_years_of_last5"]),
        ("negative free cash flow over 5 years", (df["fcf_sum5"].fillna(-1) <= 0) if q["require_positive_fcf_5y"] else False),
        ("share count grew too fast", df["share_change5"] > q["max_share_growth_5y"]),
    ]
    return [(label, pd.Series(mask, index=df.index).fillna(False).astype(bool)) for label, mask in checks]


def apply_basic_gates(df: pd.DataFrame, cfg: dict, today: dt.date) -> pd.DataFrame:
    """Add `fail_reason` (the first gate failed; empty when the company passes) and `all_fail_reasons`."""
    checks = gate_checks(df, cfg, today)
    reason = pd.Series("", index=df.index, dtype=object)
    every = pd.Series("", index=df.index, dtype=object)
    for label, mask in checks:
        reason = reason.where((reason != "") | ~mask, label)
        every = every.where(~mask, every.where(every == "", every + "; ") + label)
    out = df.copy()
    out["fail_reason"] = reason
    out["all_fail_reasons"] = every
    return out


def industry_exclusion(sic: float | None, rnd_to_revenue: float, flags: list[str], cfg: dict) -> str:
    """Reason to exclude based on industry code and filing-history flags, or '' to keep."""
    ex = cfg["exclusions"]
    sic = int(sic) if sic is not None and not pd.isna(sic) else None
    if sic == BLANK_CHECK_SIC or any("SPAC" in f or "blank check" in f for f in flags):
        return "SPAC or blank-check history"
    if ex["financials"] and sic is not None and sic in FINANCIAL_SIC:
        return "financial company (bank, insurer, REIT, lender)"
    if ex["biotech"] and sic in BIOTECH_SIC:
        return "biotech"
    if ex["biotech"] and sic == PHARMA_SIC and not (rnd_to_revenue < ex["pharma_max_rd_to_revenue"]):
        return "drug developer (R&D-heavy pharma)"
    if any("bankruptcy" in f.lower() for f in flags):
        return "recent bankruptcy filing"
    return ""


def score(df: pd.DataFrame, weights: dict) -> pd.DataFrame:
    """Percentiles, pillar scores, total score, and metric coverage for the eligible companies."""
    out = df.copy()
    for pillar, metrics in PILLARS.items():
        num = pd.Series(0.0, index=out.index)
        den = pd.Series(0.0, index=out.index)
        for metric, direction, w, required in metrics:
            vals = pd.to_numeric(out[metric], errors="coerce")
            pct = (vals * direction).rank(pct=True) * 100
            out[f"pct_{metric}"] = pct
            if required:
                num += pct.fillna(MISSING_PERCENTILE) * w
                den += w
            else:  # optional metrics count only where reported (service firms have no gross margin)
                num += pct.fillna(0) * w
                den += np.where(pct.notna(), w, 0.0)
        out[f"score_{pillar}"] = num / den
    total_w = sum(weights[p] for p in PILLARS)
    out["score_total"] = sum(out[f"score_{p}"] * weights[p] for p in PILLARS) / total_w
    out["coverage"] = out[REQUIRED].notna().mean(axis=1)
    return out


def shortlist(scored: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    s = cfg["shortlist"]
    ok = (scored["coverage"] >= s["min_metric_coverage"]) & (scored["upside_3y"] >= s["min_upside_3y"])
    top = scored[ok].sort_values("score_total", ascending=False).head(int(s["size"])).copy()
    top["rank"] = range(1, len(top) + 1)
    return top

"""Metrics and scoring on realistic company histories (dollar figures in USD)."""
import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

from screener import metrics, score
from screener.sec import DURATION, INSTANT

TODAY = dt.date(2026, 12, 2)
CFG = {
    "universe": {"min_market_cap_musd": 50, "max_market_cap_musd": 5000, "min_price": 2.0,
                 "min_avg_dollar_volume_kusd": 200},
    "exclusions": {"financials": True, "biotech": True, "pharma_max_rd_to_revenue": 0.15},
    "quality_gates": {"min_years_history": 5, "min_profitable_years_of_last5": 4,
                      "require_profitable_latest_year": True, "require_positive_fcf_5y": True,
                      "min_revenue_musd": 25, "max_share_growth_5y": 0.30, "max_data_age_months": 16},
    "valuation": {"fair_multiple": 15.0, "max_growth_assumed": 0.25, "horizon_years": 3, "tax_rate": 0.21},
    "weights": {"moat": 0.25, "earnings": 0.15, "growth": 0.20, "balance_sheet": 0.15, "price": 0.25},
    "shortlist": {"size": 25, "min_upside_3y": 0.15, "min_metric_coverage": 0.7, "picks": 5},
}
YEARS = list(range(2016, 2026))


def company(revenue, op_margin, shares_m, capex_pct=0.03, debt=20e6, cash=60e6, equity_start=150e6,
            interest=1e6, years=YEARS, net_margin_ratio=0.74, ocf_ratio=1.1, dividends_pct=0.0):
    rows, equity = [], equity_start
    for y, rev, m, sh in zip(years, revenue, op_margin, shares_m):
        op = rev * m
        ni = op * net_margin_ratio
        equity += ni * (1 - dividends_pct)
        rows.append({
            "year": y, "fy_end": f"{y}-12-31", "revenue": rev, "operating_income": op, "net_income": ni,
            "gross_profit": rev * (m + 0.25), "interest_expense": interest, "ocf": max(ni, 0) * ocf_ratio + rev * 0.02,
            "capex": rev * capex_pct, "dividends_paid": ni * dividends_pct, "shares_diluted": sh * 1e6,
            "eps_diluted": ni / (sh * 1e6), "equity": equity, "debt": debt, "cash": cash,
            "current_assets": 3 * rev / 10, "current_liabilities": rev / 10,
        })
    g = pd.DataFrame(rows).set_index("year")
    for col in list(DURATION) + list(INSTANT):
        if col not in g:
            g[col] = np.nan
    return g


def compounder():
    rev = [200e6 * 1.12 ** i for i in range(10)]
    return company(rev, [0.20] * 10, [50 * 0.99 ** i for i in range(10)], dividends_pct=0.4)


def cyclical():
    # Flat over the decade, then a boom: margins at a peak far above their ten-year norm.
    rev = [300e6, 250e6, 200e6, 280e6, 350e6, 300e6, 220e6, 260e6, 400e6, 520e6]
    return company(rev, [0.05, 0.02, -0.03, 0.06, 0.12, 0.08, -0.02, 0.04, 0.18, 0.28], [40] * 10)


def diluter():
    rev = [100e6 * 1.2 ** i for i in range(10)]
    return company(rev, [0.10] * 10, [20 * 1.18 ** i for i in range(10)])


def run_one(g, price):
    return metrics.company_metrics(g, None, price, CFG["valuation"], TODAY)


def test_upside_formula_matches_hand_calculation():
    # 100 of owner earnings growing 10% for 3 years, valued at 15x, plus cash generated, on a 1,000 market cap.
    up = metrics.upside_if_things_go_right(100, 0.10, 1000, 0, 15, 3)
    assert up == pytest.approx(((15 * 133.1 + 364.1) / 1000) ** (1 / 3) - 1, rel=1e-6)


def test_compounder_metrics_are_sensible():
    m = run_one(compounder(), price=10.0)  # about 45.7M shares -> ~$457M market cap on ~$73M earnings
    assert m["years_history"] == 10 and m["fiscal_year"] == 2025
    assert m["rev_cagr5"] == pytest.approx(0.12, abs=1e-6)
    assert m["share_change5"] == pytest.approx(0.99 ** 5 - 1, abs=1e-6)
    assert m["eps_cagr5"] > 0.12                      # buybacks lift per-share growth above revenue growth
    assert m["roic_med5"] > 0.15 and m["loss_years10"] == 0
    assert m["opm_cv10"] == pytest.approx(0.0, abs=1e-9)
    assert 5 < m["pe"] < 8
    assert m["upside_3y"] > 0.40                      # cheap and growing: clears a 40%/yr scenario


def test_price_for_50pct_is_where_the_scenario_returns_50pct():
    m = run_one(compounder(), price=10.0)
    p50 = m["price_for_50pct"]
    assert 0 < p50
    at_p50 = metrics.upside_if_things_go_right(m["owner_earnings"], m["growth_assumed"], p50 * m["shares_now"],
                                               m["net_debt"], 15.0, 3)
    assert at_p50 == pytest.approx(0.50, abs=1e-9)
    assert (p50 > 10.0) == (m["upside_3y"] > 0.50)   # today's upside above 50% means today's price is below it


def test_stock_pay_counts_against_owner_earnings():
    g = compounder()
    base = run_one(g, 10.0)
    paid_in_stock = g.copy()
    paid_in_stock["sbc"] = paid_in_stock["revenue"] * 0.05   # stock pay of 5% of revenue
    m = run_one(paid_in_stock, 10.0)
    assert m["owner_earnings"] < 0.75 * base["owner_earnings"]
    assert m["upside_3y"] < base["upside_3y"]


def test_return_on_capital_does_not_subtract_cash():
    g = compounder()
    rich = g.copy()
    rich["cash"] = rich["equity"] * 0.95                    # a cash pile nearly as big as equity
    assert run_one(rich, 10.0)["roic_med5"] == pytest.approx(run_one(g, 10.0)["roic_med5"])
    assert run_one(rich, 10.0)["roic_med5"] < 0.5


def test_gates_catch_diluters_and_thin_data():
    rows = {}
    for cik, (g, price) in {1: (compounder(), 10.0), 2: (cyclical(), 20.0), 3: (diluter(), 5.0)}.items():
        rows[cik] = run_one(g, price)
    thin = compounder().tail(5).assign(ocf=np.nan)
    rows[4] = run_one(thin, 10.0)
    df = pd.DataFrame.from_dict(rows, orient="index")
    df["price"] = [10.0, 20.0, 5.0, 10.0]
    df["avg_dollar_volume_kusd"] = 900.0
    df["listing_ok"] = True
    gated = score.apply_basic_gates(df, CFG, TODAY)
    assert gated.loc[1, "fail_reason"] == ""
    assert gated.loc[3, "fail_reason"] == "share count grew too fast"
    assert gated.loc[1, "all_fail_reasons"] == ""
    assert "share count grew too fast" in gated.loc[3, "all_fail_reasons"]
    assert gated.loc[4, "fail_reason"] == "negative free cash flow over 5 years"


def test_quality_beats_cyclical_and_expensive_name_misses_shortlist():
    rows = {1: run_one(compounder(), 10.0), 2: run_one(cyclical(), 20.0),
            5: run_one(compounder(), 60.0)}  # same business at 6x the price
    df = pd.DataFrame.from_dict(rows, orient="index")
    scored = score.score(df, CFG["weights"])
    assert scored.loc[1, "score_total"] > scored.loc[2, "score_total"]
    assert scored.loc[1, "score_moat"] > scored.loc[2, "score_moat"]
    assert scored.loc[1, "score_price"] > scored.loc[5, "score_price"]
    short = score.shortlist(scored, CFG)
    assert 1 in short.index and 5 not in short.index  # upside at 6x the price falls below 15%/yr
    assert short.loc[1, "rank"] == 1


def test_missing_metrics_cannot_score_100():
    rows = {1: run_one(compounder(), 10.0), 2: run_one(cyclical(), 20.0)}
    df = pd.DataFrame.from_dict(rows, orient="index")
    df.loc[2, [m for m in score.REQUIRED if m not in ("oe_yield", "ebit_yield", "upside_3y")]] = np.nan
    scored = score.score(df, CFG["weights"])
    assert scored.loc[2, "score_total"] < 60 and scored.loc[2, "coverage"] < 0.3


@pytest.mark.parametrize("sic,rnd,flags,expected", [
    (6022, 0.0, [], "financial"), (2836, 0.3, [], "biotech"), (2834, 0.30, [], "drug developer"),
    (2834, 0.05, [], ""), (3491, 0.0, ["Former SPAC: was 'X Acquisition Corp' until 2023-05-01"], "SPAC"),
    (6770, 0.0, [], "SPAC"), (3491, 0.0, ["Headquarters outside the US (China)"], ""),
])
def test_industry_exclusions(sic, rnd, flags, expected):
    reason = score.industry_exclusion(sic, rnd, flags, CFG)
    assert (expected in reason) if expected else reason == ""

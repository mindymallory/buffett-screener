"""Per-company metrics from up to ten fiscal years of SEC data plus today's price.

Metric names are grouped into the five pillars in score.py. Every ratio is computed
from reported figures; nothing here is a forecast except the clearly labeled
"upside if things go right" scenario.
"""
from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pandas as pd

NAN = float("nan")


def _f(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return NAN
    return x if math.isfinite(x) else NAN


def cagr(start: float, end: float, years: float) -> float:
    start, end = _f(start), _f(end)
    if not (start > 0 and end > 0 and years > 0):
        return NAN
    return (end / start) ** (1.0 / years) - 1.0


def _span_growth(s: pd.Series, max_years: int = 5) -> float:
    """CAGR from the value max_years before the last year (or the earliest year at least 3 back)."""
    s = s.dropna()
    if len(s) < 2:
        return NAN
    last_year = s.index.max()
    for back in range(max_years, 2, -1):
        if last_year - back in s.index:
            return cagr(s.loc[last_year - back], s.loc[last_year], back)
    return NAN


def _smoothed_growth(s: pd.Series) -> float:
    """Growth between three-year averages whose centers are five years apart (fewer when history is short)."""
    s = s.dropna()
    if len(s) < 4:
        return NAN
    last = s.index.max()
    end_years = [y for y in (last, last - 1, last - 2) if y in s.index]
    if len(end_years) < 2:
        return NAN
    end_center = float(np.mean(end_years))
    for gap in (5, 4, 3):
        start_years = [y for y in (last - gap - 2, last - gap - 1, last - gap) if y in s.index]
        if len(start_years) >= 2:
            years = end_center - float(np.mean(start_years))
            return cagr(s.loc[start_years].mean(), s.loc[end_years].mean(), years)
    return NAN


def _future_equity(owner_earnings: float, growth: float, net_debt: float, fair_multiple: float, years: int) -> float:
    """Equity value at the horizon: owner earnings grown at `growth`, valued at `fair_multiple`,
    plus the cash generated along the way, less today's net debt."""
    oe, g = _f(owner_earnings), _f(growth)
    if not oe > 0 or math.isnan(g):
        return NAN
    future_oe = oe * (1 + g) ** years
    cash_generated = sum(oe * (1 + g) ** t for t in range(1, years + 1))
    return fair_multiple * future_oe + cash_generated - (_f(net_debt) if math.isfinite(_f(net_debt)) else 0.0)


def upside_if_things_go_right(owner_earnings: float, growth: float, market_cap: float, net_debt: float,
                              fair_multiple: float, years: int) -> float:
    """Annualized return if owner earnings grow at `growth` for `years`, the business is then
    valued at `fair_multiple` times owner earnings, and the cash it generates along the way is kept."""
    mc = _f(market_cap)
    future_equity = _future_equity(owner_earnings, growth, net_debt, fair_multiple, years)
    if math.isnan(future_equity) or not mc > 0:
        return NAN
    if future_equity <= 0:
        return -1.0
    return min((future_equity / mc) ** (1.0 / years) - 1.0, 3.0)


def price_for_annual_return(owner_earnings: float, growth: float, net_debt: float, fair_multiple: float,
                            years: int, shares: float, target: float) -> float:
    """Share price at which the same scenario returns `target` a year: the 'compelling below' price."""
    future_equity = _future_equity(owner_earnings, growth, net_debt, fair_multiple, years)
    sh = _f(shares)
    if math.isnan(future_equity) or future_equity <= 0 or not sh > 0:
        return NAN
    return future_equity / (1 + target) ** years / sh


def company_metrics(g: pd.DataFrame, latest: pd.Series | None, price: float, cfg: dict, today: dt.date) -> dict:
    """All metrics and gate inputs for one company. `g` is its annual panel indexed by year."""
    g = g.sort_index()
    full = g[g["revenue"].notna() & g["net_income"].notna()]
    m: dict = {"years_history": int(len(full))}
    if full.empty:
        return m
    last_year = int(full.index.max())
    h = full.loc[full.index >= last_year - 9]
    last = h.loc[last_year]
    m["fy_end"] = last.get("fy_end")
    m["fiscal_year"] = last_year
    fixes = h["data_fixes"] if "data_fixes" in h.columns else pd.Series(dtype=object)
    m["data_fixes"] = [f"{y}: {note}" for y, notes in fixes.items() if isinstance(notes, list) for note in notes]
    tax, fair, horizon, gcap = cfg["tax_rate"], cfg["fair_multiple"], int(cfg["horizon_years"]), cfg["max_growth_assumed"]

    rev, ni = h["revenue"], h["net_income"]
    opinc = h["operating_income"].where(h["operating_income"].notna(),
                                        h["pretax_income"] + h["interest_expense"].fillna(0))
    ocf = h["ocf"]
    capex = h["capex"].abs().fillna(0)
    # Owner cash flow: operating cash flow less capital spending and stock-based pay. Cash flow
    # statements add stock pay back; Buffett counted it as the real expense it is.
    sbc = h["sbc"].abs().fillna(0) if "sbc" in h.columns else 0.0
    fcf = ocf - capex - sbc
    gp = h["gross_profit"].where(h["gross_profit"].notna(), rev - h["cost_of_revenue"])
    shares = h["shares_diluted"].where(h["shares_diluted"] > 0)
    eps = h["eps_diluted"].where(h["eps_diluted"].notna(), ni / shares)
    # Return on all the capital owners and lenders have put in. Cash is not subtracted: customer
    # float and idle cash would otherwise shrink the base toward zero and cap returns at 100%.
    invested = h["equity"] + h["debt"].fillna(0)
    roic = (opinc * (1 - tax)) / invested
    roic = roic.where(invested > 0, np.where(opinc > 0, 1.0, np.nan)).clip(-1, 1)
    opm = (opinc / rev).where(rev > 0)
    gm = (gp / rev).where(rev > 0)
    w5 = h.index >= last_year - 4

    # Moat: high, durable returns and steady margins.
    m["roic_med5"] = _f(roic[w5].median())
    m["roic_min5"] = _f(roic[w5].min())
    m["gm_med5"] = _f(gm[w5].median())
    m["opm_med5"] = _f(opm[w5].median())
    o = opm.dropna()
    m["opm_cv10"] = _f(o.std() / o.mean()) if len(o) >= 5 and o.mean() > 0 else NAN
    recent = opm.loc[[y for y in (last_year, last_year - 1) if y in opm.index]].mean()
    early = opm.loc[[y for y in (last_year - 5, last_year - 6) if y in opm.index]].mean()
    m["margin_trend"] = _f(recent - early)

    # Earnings power: consistent profits that turn into cash without heavy reinvestment.
    m["loss_years10"] = int((ni < 0).sum())
    m["profitable_last5"] = int((ni[w5] > 0).sum())
    ni5, ocf5, fcf5 = ni[w5].sum(), ocf[w5].sum(min_count=1), fcf[w5].sum(min_count=1)
    m["fcf_sum5"] = _f(fcf5)
    m["fcf_conversion5"] = _f(np.clip(fcf5 / ni5, -1, 2)) if ni5 > 0 else NAN
    m["capex_intensity5"] = _f(np.clip(capex[w5].sum() / ocf5, 0, 2)) if _f(ocf5) > 0 else NAN

    # Growth, per share where it matters.
    m["rev_cagr5"] = _span_growth(rev)
    m["eps_cagr5"] = _smoothed_growth(eps)
    m["bvps_cagr5"] = _span_growth((h["equity"] / shares).where(h["equity"] > 0))
    dps = (h["dividends_paid"].abs().fillna(0) / shares)
    if last_year - 5 in eps.index and pd.notna(eps.get(last_year - 5)):
        retained = (eps - dps).loc[[y for y in range(last_year - 4, last_year + 1) if y in eps.index]].sum()
        m["rore5"] = _f(np.clip((eps[last_year] - eps[last_year - 5]) / retained, -1, 2)) if retained > 0 else NAN
    else:
        m["rore5"] = NAN

    # Balance sheet: latest quarter when it is fresher than the last annual report.
    use_latest = latest is not None and pd.notna(latest.get("assets"))
    src = latest if use_latest else last
    debt_now = _f(src.get("debt")) if pd.notna(src.get("debt")) else 0.0
    cash_now = (_f(src.get("cash")) if pd.notna(src.get("cash")) else 0.0) + \
               (_f(src.get("short_term_investments")) if pd.notna(src.get("short_term_investments")) else 0.0)
    equity_now = _f(src.get("equity"))
    m["bs_as_of"] = src.get("bs_as_of") if use_latest else last.get("fy_end")
    m["debt"], m["cash"], m["equity"] = debt_now, cash_now, equity_now
    # Owner earnings: half recent free cash flow, half "earning power" (today's revenue at the
    # company's typical ten-year free-cash margin), so a cyclical peak can't pass for a new normal.
    fcf_recent = fcf.dropna()
    recent_oe = 0.5 * _f(fcf_recent.iloc[-1]) + 0.5 * _f(fcf_recent.tail(3).mean()) if len(fcf_recent) else NAN
    fcf_margin = (fcf / rev).where(rev > 0).dropna()
    normal_oe = _f(rev[last_year] * fcf_margin.median()) if len(fcf_margin) >= 5 else NAN
    oe = 0.5 * recent_oe + 0.5 * normal_oe if math.isfinite(normal_oe) else recent_oe
    m["owner_earnings_recent"], m["owner_earnings_normal"], m["owner_earnings"] = recent_oe, normal_oe, oe
    net_debt = debt_now - cash_now
    m["net_debt"] = net_debt
    # Net cash is the best possible position; companies with it tie rather than being ranked by a meaningless ratio.
    m["net_debt_to_oe"] = _f(max(net_debt, 0.0) / oe) if oe > 0 else NAN
    m["debt_to_equity"] = _f(debt_now / equity_now) if equity_now > 0 else NAN
    interest = _f(last.get("interest_expense"))
    op_last = _f(opinc.get(last_year))
    if interest > 0:
        m["interest_coverage"] = _f(np.clip(op_last / interest, -10, 100))
    else:
        m["interest_coverage"] = 100.0 if op_last > 0 else NAN
    ca, cl = _f(src.get("current_assets")), _f(src.get("current_liabilities"))
    m["current_ratio"] = _f(np.clip(ca / cl, 0, 10)) if cl > 0 else NAN
    m["share_change5"] = _span_total_change(shares)

    # Price.
    shares_now = _f(latest.get("shares_outstanding")) if latest is not None else NAN
    if not shares_now > 0:
        shares_now = _f(shares.dropna().iloc[-1]) if shares.notna().any() else NAN
    m["shares_now"] = shares_now
    mcap = _f(price) * shares_now
    m["market_cap"] = mcap
    ev = mcap + net_debt
    m["enterprise_value"] = ev
    if ev > 0:
        m["oe_yield"] = _f(np.clip(oe / ev, -1, 1))
        m["ebit_yield"] = _f(np.clip(op_last / ev, -1, 1))
    else:  # cash exceeds the market value: a Graham-style bargain if it earns money
        m["oe_yield"] = 1.0 if oe > 0 else NAN
        m["ebit_yield"] = 1.0 if op_last > 0 else NAN
    m["pe"] = _f(mcap / ni[last_year]) if ni[last_year] > 0 else NAN
    growth_inputs = [x for x in (m["rev_cagr5"], _span_growth(rev, 9), m["eps_cagr5"], _span_growth(fcf / shares))
                     if math.isfinite(x)]
    m["growth_assumed"] = float(np.clip(np.median(growth_inputs), 0, gcap)) if growth_inputs else 0.0
    m["upside_3y"] = upside_if_things_go_right(oe, m["growth_assumed"], mcap, net_debt, fair, horizon)
    m["price_for_50pct"] = price_for_annual_return(oe, m["growth_assumed"], net_debt, fair, horizon, shares_now, 0.50)

    # Gate inputs.
    m["revenue_last"] = _f(rev[last_year])
    m["net_income_last"] = _f(ni[last_year])
    m["rnd_to_revenue"] = _f(h["rnd"].get(last_year) / rev[last_year]) if rev[last_year] > 0 else NAN
    return m


def _span_total_change(shares: pd.Series, max_years: int = 5) -> float:
    s = shares.dropna()
    if len(s) < 2:
        return NAN
    last = s.index.max()
    for back in range(max_years, 2, -1):
        if last - back in s.index and s.loc[last - back] > 0:
            return _f(s.loc[last] / s.loc[last - back] - 1)
    return NAN


def history_table(g: pd.DataFrame, tax: float) -> pd.DataFrame:
    """Ten-year table for the dossier, in millions except per-share figures and ratios."""
    g = g.sort_index()
    full = g[g["revenue"].notna() & g["net_income"].notna()].tail(10)
    opinc = full["operating_income"].where(full["operating_income"].notna(),
                                           full["pretax_income"] + full["interest_expense"].fillna(0))
    sbc = full["sbc"].abs().fillna(0) if "sbc" in full.columns else 0.0
    fcf = full["ocf"] - full["capex"].abs().fillna(0) - sbc
    cash = full["cash"].fillna(0) + full["short_term_investments"].fillna(0)
    invested = full["equity"] + full["debt"].fillna(0)
    roic = ((opinc * (1 - tax)) / invested).where(invested > 0)
    shares = full["shares_diluted"].where(full["shares_diluted"] > 0)
    eps = full["eps_diluted"].where(full["eps_diluted"].notna(), full["net_income"] / shares)
    return pd.DataFrame({
        "Fiscal year end": full["fy_end"],
        "Revenue": full["revenue"] / 1e6,
        "Operating income": opinc / 1e6,
        "Net income": full["net_income"] / 1e6,
        "Owner cash flow": fcf / 1e6,
        "Op margin": opinc / full["revenue"],
        "ROIC": roic,
        "EPS (diluted)": eps,
        "Diluted shares (M)": shares / 1e6,
        "Debt": full["debt"] / 1e6,
        "Cash": cash / 1e6,
        "Equity": full["equity"] / 1e6,
    })

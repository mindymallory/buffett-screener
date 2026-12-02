"""SEC EDGAR data.

* XBRL "frames" give one reported value per company for a given line item and calendar
  period. A few hundred requests build a ten-year panel for every US filer at once.
* "Submissions" give each company's industry code (SIC), former names, address, and
  filing history, used for exclusions and red flags.
* "Company facts" give every value a company has reported, used for trailing-twelve-month
  figures on the shortlist.
* The latest 10-K supplies the business description for the dossier.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from collections import defaultdict

import numpy as np
import pandas as pd

from .http import CACHE_DIR, sec_bytes, sec_json

log = logging.getLogger(__name__)

FRAMES_URL = "https://data.sec.gov/api/xbrl/frames/{tax}/{tag}/{unit}/{period}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"

# Line items over a fiscal year. Alternatives are listed in order of preference.
DURATION = {
    "revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet"],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "gross_profit": ["GrossProfit"],
    "operating_income": ["OperatingIncomeLoss"],
    "pretax_income": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "net_income": ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"],
    "interest_expense": ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
    "sga": ["SellingGeneralAndAdministrativeExpense"],
    "rnd": ["ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"],
    "dna": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
            "DepreciationAmortizationAndAccretionNet", "Depreciation"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    # Oil and gas producers report drilling spending under their own tags; the largest figure is used.
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
              "PaymentsToAcquireOilAndGasPropertyAndEquipment", "PaymentsToExploreAndDevelopOilAndGasProperties",
              "PaymentsToAcquireOilAndGasProperty"],
    "sbc": ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    "dividends_paid": ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
    "eps_diluted": ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"],
    "shares_diluted": ["WeightedAverageNumberOfDilutedSharesOutstanding",
                       "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"],
}
# Balance-sheet items at a point in time.
INSTANT = {
    "assets": ["Assets"],
    "liabilities": ["Liabilities"],
    "current_assets": ["AssetsCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"],
    "short_term_investments": ["ShortTermInvestments", "MarketableSecuritiesCurrent",
                               "AvailableForSaleSecuritiesDebtSecuritiesCurrent"],
    "goodwill": ["Goodwill"],
    # Debt pieces, combined by total_debt() because companies tag debt in many ways.
    "lt_debt": ["LongTermDebt"],
    "lt_debt_noncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"],
    "debt_current": ["DebtCurrent"],
    "lt_debt_current": ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"],
    "st_borrowings": ["ShortTermBorrowings"],
    "commercial_paper": ["CommercialPaper"],
    "line_of_credit": ["LineOfCredit", "LongTermLineOfCredit"],
    "notes_payable": ["NotesPayable"],
    "convertible_debt": ["ConvertibleNotesPayable", "ConvertibleDebtNoncurrent"],
    # Single-line totals some companies use instead (Trinity, LKQ).
    "debt_total": ["DebtLongtermAndShorttermCombinedAmount", "DebtAndCapitalLeaseObligations",
                   "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"],
}
UNITS = {"eps_diluted": "USD-per-shares", "shares_diluted": "shares"}
TAKE_MAX = {"revenue", "capex"}  # the larger is the total (or, for capex, the conservative choice)
DEBT_FIELDS = ["lt_debt", "lt_debt_noncurrent", "debt_current", "lt_debt_current", "st_borrowings",
               "commercial_paper", "line_of_credit", "notes_payable", "convertible_debt", "debt_total"]


# ---------------------------------------------------------------- frames ----

def _frame_max_age(period: str, today: dt.date) -> float | None:
    """Old periods never change; recent ones are refreshed every month."""
    year = int(period[2:6])
    return None if year <= today.year - 3 else 25


def fetch_frame(tax: str, tag: str, unit: str, period: str, today: dt.date) -> list[dict]:
    url = FRAMES_URL.format(tax=tax, tag=tag, unit=unit, period=period)
    cache = CACHE_DIR / "sec" / "frames" / f"{tax}_{tag}_{unit}_{period}.json.gz"
    obj = sec_json(url, cache, _frame_max_age(period, today))
    return obj.get("data", []) if obj else []


# Fields whose alternative tags mean the same thing, so a 100x disagreement can only be a
# filing that entered thousands or millions as dollars. (Cash and debt tags differ in scope,
# so they're excluded.)
SAME_MEANING = set(DURATION) | {"equity"}
SCALE_GAP = 100.0


def _collect(field: str, tags: list[str], unit: str, period: str, today: dt.date) -> dict[int, tuple]:
    """cik -> (value, end date) for one field and period, applying tag preference or max.

    The SEC's frames keep each company's most recently filed value, so one later filing with a
    scale error (thousands entered as dollars) can overwrite years of good numbers. When
    same-meaning tags disagree by 100x or more, the larger one is taken.
    """
    seen: dict[int, list[tuple]] = defaultdict(list)
    for tag in tags:  # in order of preference
        for d in fetch_frame("us-gaap", tag, unit, period, today):
            if d.get("val") is not None:
                seen[int(d["cik"])].append((float(d["val"]), d.get("end")))
    out: dict[int, tuple] = {}
    for cik, vals in seen.items():
        if field in TAKE_MAX:
            out[cik] = max(vals, key=lambda v: v[0])
            continue
        chosen = vals[0]
        if field in SAME_MEANING:
            biggest = max(vals, key=lambda v: abs(v[0]))
            if abs(chosen[0]) * SCALE_GAP <= abs(biggest[0]):
                chosen = biggest
        out[cik] = chosen
    return out


SCALE_CHECK_FIELDS = ["revenue", "gross_profit", "operating_income", "ocf", "assets", "equity"]


def repair_scale_errors(df: pd.DataFrame) -> pd.DataFrame:
    """Fix or blank values that a mis-scaled filing shrank by a thousand or a million.

    * Net income far from diluted EPS x diluted shares is replaced by that product.
    * A value under 1/300 of the company's typical size for that line is treated as missing.
    Each fix is recorded in a `data_fixes` column so the dossier can say what was changed.
    """
    df = df.copy()
    notes = pd.Series([[] for _ in range(len(df))], index=df.index, dtype=object)
    implied = df["eps_diluted"] * df["shares_diluted"]
    ratio = (df["net_income"] / implied).abs()
    bad_ni = (implied.abs() > 1e6) & df["net_income"].notna() & ((ratio < 1 / SCALE_GAP) | (ratio > SCALE_GAP))
    for idx in df.index[bad_ni]:
        notes[idx] = notes[idx] + [f"net income {df.at[idx, 'net_income']:,.0f} replaced by EPS x shares"]
    df.loc[bad_ni, "net_income"] = implied[bad_ni]
    for field in SCALE_CHECK_FIELDS:
        typical = df[field].abs().where(df[field] != 0).groupby(level="cik").transform("median")
        tiny = (typical > 5e6) & df[field].notna() & (df[field] != 0) & (df[field].abs() * 300 < typical)
        for idx in df.index[tiny]:
            notes[idx] = notes[idx] + [f"{field.replace('_', ' ')} {df.at[idx, field]:,.0f} looked mis-scaled; treated as missing"]
        df.loc[tiny, field] = np.nan
    df["data_fixes"] = notes
    n = int((notes.map(len) > 0).sum())
    if n:
        log.info("Repaired or blanked suspected scale errors in %d company-years", n)
    return df


def total_debt(row: pd.Series | dict) -> float:
    """Best estimate of interest-bearing debt from the many ways companies tag it."""
    g = lambda k: float(row.get(k)) if row.get(k) is not None and not pd.isna(row.get(k)) else 0.0  # noqa: E731
    current = g("debt_current") if g("debt_current") else g("lt_debt_current") + g("st_borrowings")
    candidates = [
        g("lt_debt") + g("st_borrowings") + g("commercial_paper"),
        g("lt_debt_noncurrent") + current,
        g("line_of_credit") + g("notes_payable") + g("convertible_debt"),
        g("debt_total"),
    ]
    return max(candidates)


def _fy_quarter(fy_end: str | None) -> int | None:
    """Calendar quarter (1-4) in which a fiscal year ends, from its end date."""
    try:
        return (int(str(fy_end)[5:7]) - 1) // 3 + 1
    except (TypeError, ValueError):
        return None


def annual_panel(first_year: int, last_year: int, today: dt.date) -> pd.DataFrame:
    """One row per (cik, year): fiscal-year flows plus the balance sheet nearest that year's end."""
    records: dict[tuple, dict] = defaultdict(dict)
    for year in range(first_year, last_year + 1):
        for field, tags in DURATION.items():
            for cik, (val, end) in _collect(field, tags, UNITS.get(field, "USD"), f"CY{year}", today).items():
                rec = records[(cik, year)]
                rec[field] = val
                if field in ("net_income", "revenue") and end:
                    rec.setdefault("fy_end", end)
        for field, tags in INSTANT.items():
            for cik, (val, _end) in _collect(field, tags, "USD", f"CY{year}Q4I", today).items():
                records[(cik, year)][field] = val
        log.info("SEC frames: %d done", year)
    # A fiscal year that ends mid-year (Stride: June) has no December balance sheet yet for its
    # latest year. Fill those rows from the quarter-end nearest the fiscal year end instead.
    for year in range(max(first_year, last_year - 1), last_year + 1):
        missing = {cik for (cik, y), rec in records.items() if y == year and "assets" not in rec}
        if not missing:
            continue
        has_assets = {q: _collect("assets", INSTANT["assets"], "USD", f"CY{year}Q{q}I", today) for q in (3, 2, 1)}
        choice: dict[int, int] = {}
        for cik in missing:
            pref = _fy_quarter(records[(cik, year)].get("fy_end"))
            for q in ([pref] if pref in (1, 2, 3) else []) + [3, 2, 1]:
                if cik in has_assets[q]:
                    choice[cik] = q
                    break
        for q in (3, 2, 1):
            take = {c for c, chosen in choice.items() if chosen == q}
            if not take:
                continue
            for field, tags in INSTANT.items():
                for cik, (val, _end) in _collect(field, tags, "USD", f"CY{year}Q{q}I", today).items():
                    if cik in take:
                        records[(cik, year)][field] = val
    df = pd.DataFrame.from_dict(records, orient="index")
    df.index = pd.MultiIndex.from_tuples(df.index, names=["cik", "year"])
    for col in list(DURATION) + list(INSTANT) + ["fy_end"]:
        if col not in df.columns:
            df[col] = np.nan
    df["debt"] = df.apply(total_debt, axis=1)
    return repair_scale_errors(df.sort_index())


def _recent_quarter_ends(today: dt.date, count: int) -> list[str]:
    """Frame names for the most recent quarter-end instants, newest first, e.g. CY2026Q3I."""
    year, q = today.year, (today.month - 1) // 3 + 1  # current quarter (its end may be in the future)
    out = []
    for _ in range(count):
        out.append(f"CY{year}Q{q}I")
        q -= 1
        if q == 0:
            year, q = year - 1, 4
    return out


def latest_balance_sheets(today: dt.date) -> pd.DataFrame:
    """Each company's most recent balance sheet (from its latest 10-Q or 10-K) and share count."""
    periods = _recent_quarter_ends(today, 5)[1:]  # skip the quarter still in progress
    chosen: dict[int, dict] = {}
    for period in periods:  # newest first; keep the first quarter in which a company reports assets
        assets = _collect("assets", INSTANT["assets"], "USD", period, today)
        fields = {f: _collect(f, tags, "USD", period, today) for f, tags in INSTANT.items() if f != "assets"}
        for cik, (val, end) in assets.items():
            if cik in chosen:
                continue
            rec = {"assets": val, "bs_as_of": end}
            for f, vals in fields.items():
                if cik in vals:
                    rec[f] = vals[cik][0]
            chosen[cik] = rec
    df = pd.DataFrame.from_dict(chosen, orient="index")
    df.index.name = "cik"
    for col in INSTANT:
        if col not in df.columns:
            df[col] = np.nan
    df["debt"] = df.apply(total_debt, axis=1)
    # Cover-page share counts (dei taxonomy), newest report wins.
    shares: dict[int, tuple] = {}
    for period in _recent_quarter_ends(today, 6):
        for d in fetch_frame("dei", "EntityCommonStockSharesOutstanding", "shares", period, today):
            cik, end = int(d["cik"]), d.get("end") or ""
            if d.get("val") and (cik not in shares or end > shares[cik][1]):
                shares[cik] = (float(d["val"]), end)
    df["shares_outstanding"] = pd.Series({k: v[0] for k, v in shares.items()})
    df["shares_as_of"] = pd.Series({k: v[1] for k, v in shares.items()})
    return df


# ----------------------------------------------------------- submissions ----

US_STATES = set(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
    "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR VI GU".split()
)
SPAC_NAME = re.compile(r"acquisition\s+(corp|co\b|company|holdings|inc)|merger\s+corp|blank\s+check|\bspac\b", re.I)


def submissions(cik: int, max_age_days: float = 30) -> dict | None:
    cache = CACHE_DIR / "sec" / "submissions" / f"CIK{cik:010d}.json.gz"
    return sec_json(SUBMISSIONS_URL.format(cik=cik), cache, max_age_days)


def _recent_filings(sub: dict) -> pd.DataFrame:
    r = sub.get("filings", {}).get("recent", {})
    keys = ["accessionNumber", "filingDate", "form", "items", "primaryDocument", "reportDate"]
    n = len(r.get("form", []))
    return pd.DataFrame({k: r.get(k, [""] * n) for k in keys}).fillna("").astype(str)


def profile(sub: dict) -> dict:
    biz = (sub.get("addresses") or {}).get("business") or {}
    return {
        "sec_company": sub.get("name"),
        "sic": int(sub["sic"]) if str(sub.get("sic") or "").isdigit() else None,
        "sic_description": sub.get("sicDescription") or "",
        "category": (sub.get("category") or "").replace("<br>", "; "),
        "fiscal_year_end": sub.get("fiscalYearEnd") or "",
        "state_of_incorporation": sub.get("stateOfIncorporation") or "",
        "hq": ", ".join(x for x in [biz.get("city"), biz.get("stateOrCountryDescription") or biz.get("stateOrCountry")] if x),
        "hq_us": (biz.get("stateOrCountry") or "") in US_STATES,
        "former_names": [f.get("name") for f in sub.get("formerNames") or []],
    }


def red_flags(sub: dict, today: dt.date, spac_lookback_years: int = 6) -> list[str]:
    """Plain-language warnings from the filing history. Empty list means nothing found."""
    flags = []
    if SPAC_NAME.search(sub.get("name") or ""):
        flags.append("Current name looks like a SPAC")
    for f in sub.get("formerNames") or []:
        to = (f.get("to") or "")[:10]
        recent = to and dt.date.fromisoformat(to) >= today - dt.timedelta(days=365 * spac_lookback_years)
        if recent and SPAC_NAME.search(f.get("name") or ""):
            flags.append(f"Former SPAC: was '{f.get('name')}' until {to}")
    if str(sub.get("sic")) == "6770":
        flags.append("Industry code 6770 (blank check company)")
    biz = (sub.get("addresses") or {}).get("business") or {}
    if (biz.get("stateOrCountry") or "") not in US_STATES:
        where = biz.get("stateOrCountryDescription") or biz.get("stateOrCountry") or "unknown"
        flags.append(f"Headquarters outside the US ({where})")
    f = _recent_filings(sub)
    if not f.empty:
        f["date"] = pd.to_datetime(f["filingDate"], errors="coerce").dt.date
        within = lambda days: f["date"] >= today - dt.timedelta(days=days)  # noqa: E731
        late = f[within(730) & f["form"].str.startswith("NT ")]
        if len(late):
            flags.append(f"Late filing notices in the last two years: {', '.join(sorted(set(late['form'])))}")
        eightk = f[f["form"].str.startswith("8-K")]
        if (within(730)[eightk.index] & eightk["items"].str.contains("4.01")).any():
            flags.append("Changed auditors in the last two years (8-K item 4.01)")
        if (within(1095)[eightk.index] & eightk["items"].str.contains("4.02")).any():
            flags.append("Said past financials can't be relied on in the last three years (8-K item 4.02)")
        if (within(1095)[eightk.index] & eightk["items"].str.contains("1.03")).any():
            flags.append("Bankruptcy or receivership filing in the last three years (8-K item 1.03)")
        spin = f[within(1095) & f["form"].str.match(r"10-12[BG]")]
        if len(spin):
            flags.append("Registered via Form 10 in the last three years (spin-off or new registrant)")
    return flags


def latest_10k_url(sub: dict, cik: int) -> tuple[str, str] | None:
    f = _recent_filings(sub)
    tenk = f[f["form"].isin(["10-K", "10-KT", "20-F", "40-F"])]  # 20-F/40-F: foreign filers' annual reports
    if tenk.empty:
        return None
    r = tenk.iloc[0]
    url = ARCHIVE_URL.format(cik=int(cik), acc=r["accessionNumber"].replace("-", ""), doc=r["primaryDocument"])
    return url, r["filingDate"]


# --------------------------------------------------------- company facts ----

def company_facts(cik: int, max_age_days: float = 20) -> dict | None:
    cache = CACHE_DIR / "sec" / "facts" / f"CIK{cik:010d}.json.gz"
    return sec_json(FACTS_URL.format(cik=cik), cache, max_age_days)


def _days(a: str, b: str) -> int:
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


PERIODIC_FORMS = {"10-K", "10-K/A", "10-KT", "10-KT/A", "10-Q", "10-Q/A"}


def _dedupe(items: list[dict]) -> list[dict]:
    """Keep the most recently filed value for each (start, end) period."""
    best: dict[tuple, dict] = {}
    for x in items:
        key = (x.get("start"), x["end"])
        if key not in best or (x.get("filed") or "") > (best[key].get("filed") or ""):
            best[key] = x
    return list(best.values())


def ttm(facts: dict, tags: list[str], unit: str = "USD") -> dict | None:
    """Trailing twelve months = latest fiscal year + latest year-to-date - same period a year earlier."""
    gaap = (facts or {}).get("facts", {}).get("us-gaap", {})
    best = None
    for tag in tags:
        items = gaap.get(tag, {}).get("units", {}).get(unit, [])
        # Only the company's own annual and quarterly reports; registration statements and
        # 8-Ks sometimes carry mis-scaled copies of the same figures.
        items = _dedupe([x for x in items if x.get("start") and x.get("end") and x.get("val") is not None
                         and x.get("form", "10-K") in PERIODIC_FORMS])
        annual = [x for x in items if 350 <= _days(x["start"], x["end"]) <= 380]
        if not annual:
            continue
        fy = max(annual, key=lambda x: x["end"])
        result = {"value": float(fy["val"]), "end": fy["end"], "basis": f"fiscal year to {fy['end']}", "tag": tag}
        fy_end = dt.date.fromisoformat(fy["end"])
        ytd = [x for x in items if x["end"] > fy["end"]
               and abs((dt.date.fromisoformat(x["start"]) - fy_end).days - 1) <= 10
               and _days(x["start"], x["end"]) < 350]
        if ytd:
            cur = max(ytd, key=lambda x: x["end"])
            span = _days(cur["start"], cur["end"])
            target = dt.date.fromisoformat(cur["end"]) - dt.timedelta(days=365)
            prior = [x for x in items if abs((dt.date.fromisoformat(x["end"]) - target).days) <= 10
                     and abs(_days(x["start"], x["end"]) - span) <= 10]
            if prior:
                p = max(prior, key=lambda x: x.get("filed") or "")
                result = {"value": float(fy["val"]) + float(cur["val"]) - float(p["val"]),
                          "end": cur["end"], "basis": f"twelve months to {cur['end']}", "tag": tag}
        if best is None or result["end"] > best["end"]:
            best = result
    return best


# ------------------------------------------------------------ 10-K text ----

def html_to_text(html: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "ix:header"]):
        t.decompose()
    for t in soup.find_all(style=re.compile(r"display:\s*none", re.I)):
        t.decompose()
    text = soup.get_text("\n")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text)


ITEM1 = re.compile(r"item\s*1\s*[\.:\-–—]?\s*business\b", re.I)
ITEM1A = re.compile(r"item\s*1a\s*[\.:\-–—]?\s*risk\s+factors", re.I)
ITEM2 = re.compile(r"item\s*2\s*[\.:\-–—]?\s*properties", re.I)
# Foreign companies file a 20-F, where the business description is Item 4.
ITEM4 = re.compile(r"item\s*4\s*[\.:\-–—]?\s*information\s+on\s+the\s+company", re.I)
ITEM4A_5 = re.compile(r"item\s*(4a\s*[\.:\-–—]?\s*unresolved|5\s*[\.:\-–—]?\s*operating\s+and\s+financial)", re.I)


def _longest_section(text: str, start_re, end_res) -> tuple[int, int] | None:
    starts = [m.start() for m in start_re.finditer(text)]
    ends = sorted(m.start() for r in end_res for m in r.finditer(text))
    best = None
    for s in starts:
        e = next((x for x in ends if x > s), None)
        if e is not None and (best is None or e - s > best[1] - best[0]):
            best = (s, e)
    if best is None or best[1] - best[0] < 1500:
        return (starts[-1], starts[-1] + 12000) if starts else None
    return best


def business_section(text: str, max_chars: int = 12000) -> str:
    """The business description (10-K Item 1, or 20-F Item 4), skipping the table of contents."""
    best = _longest_section(text, ITEM1, [ITEM1A, ITEM2]) or _longest_section(text, ITEM4, [ITEM4A_5])
    if best is None:
        return ""
    section = text[best[0]:best[1]].strip()
    if len(section) > max_chars:
        cut = section.rfind(". ", 0, max_chars)
        section = section[: cut + 1 if cut > max_chars * 0.6 else max_chars] + "\n\n[...excerpt trimmed...]"
    return section


def business_excerpt(sub: dict, cik: int, max_chars: int = 12000) -> tuple[str, str]:
    """(excerpt, source line) from the latest 10-K; empty excerpt if none could be read."""
    found = latest_10k_url(sub, cik)
    if not found:
        return "", "No 10-K or 20-F on file."
    url, filed = found
    cache = CACHE_DIR / "sec" / "tenk" / f"CIK{cik:010d}_{filed}.txt"
    if cache.exists():
        text = cache.read_text(encoding="utf-8")
    else:
        html = sec_bytes(url)
        if not html:
            return "", f"Annual report filed {filed} could not be downloaded: {url}"
        text = html_to_text(html)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(text, encoding="utf-8")
    return business_section(text, max_chars), f"Annual report filed {filed}: {url}"

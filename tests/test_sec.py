"""SEC layer tests against realistic copies of the SEC's JSON shapes (no network)."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from screener import sec

TODAY = dt.date(2026, 12, 2)


def row(cik, val, end, start=None, name="Co"):
    d = {"accn": "0000000000-26-000001", "cik": cik, "entityName": name, "loc": "US-IN", "end": end, "val": val}
    if start:
        d["start"] = start
    return d


@pytest.fixture
def frames(monkeypatch):
    store = {}

    def fake_sec_json(url, cache_file=None, max_age_days=None):
        tail = url.split("/frames/")[1][: -len(".json")]
        tax, tag, unit, period = tail.split("/")
        data = store.get((tax, tag, period))
        return None if data is None else {"taxonomy": tax, "tag": tag, "ccp": period, "uom": unit, "data": data}

    monkeypatch.setattr(sec, "sec_json", fake_sec_json)
    return store


def test_annual_panel_prefers_tags_and_builds_debt(frames):
    g = "us-gaap"
    frames[(g, "Revenues", "CY2024")] = [row(1, 120.0, "2024-12-31", "2024-01-01")]
    frames[(g, "RevenueFromContractWithCustomerExcludingAssessedTax", "CY2024")] = [
        row(1, 110.0, "2024-12-31", "2024-01-01"), row(2, 55.0, "2024-06-30", "2023-07-01")]
    frames[(g, "NetIncomeLoss", "CY2024")] = [row(1, 12.0, "2024-12-31", "2024-01-01")]
    frames[(g, "ProfitLoss", "CY2024")] = [row(1, 13.0, "2024-12-31", "2024-01-01"), row(2, 5.0, "2024-06-30", "2023-07-01")]
    frames[(g, "StockholdersEquity", "CY2024Q4I")] = [row(1, 60.0, "2024-12-31")]
    frames[(g, "LongTermDebt", "CY2024Q4I")] = [row(1, 30.0, "2024-12-31")]
    frames[(g, "ShortTermBorrowings", "CY2024Q4I")] = [row(1, 2.0, "2024-12-31")]
    frames[(g, "LongTermDebtNoncurrent", "CY2024Q4I")] = [row(2, 25.0, "2024-12-31")]
    frames[(g, "LongTermDebtCurrent", "CY2024Q4I")] = [row(2, 5.0, "2024-12-31")]

    p = sec.annual_panel(2024, 2024, TODAY)
    a, b = p.loc[(1, 2024)], p.loc[(2, 2024)]
    assert a["revenue"] == 120.0                      # larger of total and contract revenue
    assert a["net_income"] == 12.0                    # NetIncomeLoss preferred over ProfitLoss
    assert b["net_income"] == 5.0                     # falls back to ProfitLoss
    assert b["fy_end"] == "2024-06-30"
    assert a["debt"] == 32.0 and b["debt"] == 30.0
    assert a["equity"] == 60.0


def test_latest_balance_sheet_uses_newest_quarter_and_shares(frames):
    g = "us-gaap"
    frames[(g, "Assets", "CY2026Q3I")] = [row(1, 500.0, "2026-09-30")]
    frames[(g, "StockholdersEquity", "CY2026Q3I")] = [row(1, 300.0, "2026-09-30")]
    frames[(g, "Assets", "CY2026Q2I")] = [row(1, 480.0, "2026-06-30"), row(2, 90.0, "2026-06-30")]
    frames[(g, "CashAndCashEquivalentsAtCarryingValue", "CY2026Q2I")] = [row(2, 40.0, "2026-06-30")]
    frames[("dei", "EntityCommonStockSharesOutstanding", "CY2026Q4I")] = [row(1, 1_050_000.0, "2026-11-05")]
    frames[("dei", "EntityCommonStockSharesOutstanding", "CY2026Q3I")] = [row(1, 1_000_000.0, "2026-08-01"),
                                                                        row(2, 77_000.0, "2026-08-10")]
    bs = sec.latest_balance_sheets(TODAY)
    assert bs.loc[1, "assets"] == 500.0 and bs.loc[1, "bs_as_of"] == "2026-09-30"
    assert bs.loc[2, "assets"] == 90.0 and bs.loc[2, "cash"] == 40.0
    assert bs.loc[1, "shares_outstanding"] == 1_050_000.0
    assert bs.loc[2, "shares_outstanding"] == 77_000.0


def test_ttm_adds_ytd_and_uses_latest_restatement():
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {"start": "2025-01-01", "end": "2025-12-31", "val": 1000, "form": "10-K", "filed": "2026-02-20"},
        {"start": "2026-01-01", "end": "2026-09-30", "val": 800, "form": "10-Q", "filed": "2026-11-04"},
        {"start": "2025-01-01", "end": "2025-09-30", "val": 700, "form": "10-Q", "filed": "2025-11-04"},
        {"start": "2025-01-01", "end": "2025-09-30", "val": 710, "form": "10-Q", "filed": "2026-11-04"},
        {"start": "2026-07-01", "end": "2026-09-30", "val": 280, "form": "10-Q", "filed": "2026-11-04"},
    ]}}}}}
    out = sec.ttm(facts, ["Revenues"])
    assert out["value"] == 1090.0 and out["end"] == "2026-09-30"


def test_ttm_without_quarters_returns_fiscal_year():
    facts = {"facts": {"us-gaap": {"NetIncomeLoss": {"units": {"USD": [
        {"start": "2025-07-01", "end": "2026-06-30", "val": 42, "form": "10-K", "filed": "2026-08-30"},
    ]}}}}}
    out = sec.ttm(facts, ["NetIncomeLoss"])
    assert out["value"] == 42.0 and out["basis"].startswith("fiscal year")


def test_business_section_skips_table_of_contents():
    body = "We make precision valves for water utilities. " * 60
    text = ("TABLE OF CONTENTS\nItem 1. Business 3\nItem 1A. Risk Factors 9\nItem 2. Properties 15\n"
            f"PART I\nItem 1. Business\n{body}\nItem 1A. Risk Factors\nOur customers are cities.")
    out = sec.business_section(text)
    assert out.startswith("Item 1. Business") and "precision valves" in out and "Risk Factors" not in out


def test_html_to_text_drops_hidden_xbrl():
    html = (b"<html><body><div style='display:none'><ix:header>hidden dei</ix:header></div>"
            b"<p>Item 1. Business</p><p>Real text</p><script>x=1</script></body></html>")
    text = sec.html_to_text(html)
    assert "Real text" in text and "hidden dei" not in text and "x=1" not in text


def test_red_flags_from_filing_history():
    sub = {
        "name": "Acme Water Holdings Inc", "sic": "3491",
        "formerNames": [{"name": "Shiny Acquisition Corp", "from": "2021-01-01", "to": "2023-05-01"}],
        "addresses": {"business": {"stateOrCountry": "F4", "stateOrCountryDescription": "China"}},
        "filings": {"recent": {
            "accessionNumber": ["a", "b", "c", "d"],
            "filingDate": ["2026-10-01", "2026-03-31", "2026-03-15", "2021-01-05"],
            "form": ["8-K", "NT 10-K", "10-K", "8-K"],
            "items": ["4.01,9.01", "", "", "4.02"],
            "primaryDocument": ["x.htm", "y.htm", "acme-10k.htm", "z.htm"],
            "reportDate": ["", "", "2025-12-31", ""],
        }},
    }
    flags = " | ".join(sec.red_flags(sub, TODAY))
    assert "Former SPAC" in flags and "China" in flags and "NT 10-K" in flags and "4.01" in flags
    assert "4.02" not in flags  # older than three years
    url, filed = sec.latest_10k_url(sub, 1234)
    assert url == "https://www.sec.gov/Archives/edgar/data/1234/c/acme-10k.htm" and filed == "2026-03-15"


def test_later_mis_scaled_filing_loses_to_same_meaning_tag(frames):
    # Visteon 2025: a later filing tagged NetIncomeLoss in millions (213) while ProfitLoss says 213,000,000.
    g = "us-gaap"
    frames[(g, "NetIncomeLoss", "CY2025")] = [row(1111335, 213.0, "2025-12-31", "2025-01-01")]
    frames[(g, "ProfitLoss", "CY2025")] = [row(1111335, 213_000_000.0, "2025-12-31", "2025-01-01")]
    frames[(g, "Revenues", "CY2025")] = [row(1111335, 3_768_000_000.0, "2025-12-31", "2025-01-01")]
    p = sec.annual_panel(2025, 2025, TODAY)
    assert p.loc[(1111335, 2025), "net_income"] == 213_000_000.0


def test_repair_uses_eps_times_shares_and_blanks_tiny_values():
    # Grand Canyon Education 2021-2025: net income entered in thousands; one revenue year likewise.
    idx = pd.MultiIndex.from_tuples([(1434588, y) for y in range(2021, 2026)], names=["cik", "year"])
    df = pd.DataFrame({
        "net_income": [260_344.0, 184_675.0, 204_985.0, 226_234.0, 216_170.0],
        "eps_diluted": [5.92, 5.73, 6.80, 7.73, 7.71],
        "shares_diluted": [44.0e6, 32.2e6, 30.1e6, 29.3e6, 28.0e6],
        "revenue": [896.6e6, 911.3e6, 960.9e3, 1033.0e6, 1106.1e6],
        "gross_profit": np.nan,
        "operating_income": [282e6, 237e6, 249e6, 275e6, 266e6],
        "ocf": np.nan, "assets": np.nan, "equity": np.nan,
    }, index=idx)
    out = sec.repair_scale_errors(df)
    assert out.loc[(1434588, 2025), "net_income"] == pytest.approx(7.71 * 28.0e6)
    assert np.isnan(out.loc[(1434588, 2023), "revenue"])
    assert out.loc[(1434588, 2024), "revenue"] == 1033.0e6
    assert out.loc[(1434588, 2024), "operating_income"] == 275e6
    assert any("replaced by EPS" in n for n in out.loc[(1434588, 2025), "data_fixes"])


def test_oil_and_gas_drilling_counts_as_capex(frames):
    # An E&P reports a little corporate PP&E and its real drilling budget under an oil-and-gas tag.
    g = "us-gaap"
    frames[(g, "PaymentsToAcquirePropertyPlantAndEquipment", "CY2025")] = [row(821189, 40e6, "2025-12-31", "2025-01-01")]
    frames[(g, "PaymentsToAcquireOilAndGasPropertyAndEquipment", "CY2025")] = [row(821189, 6.2e9, "2025-12-31", "2025-01-01")]
    frames[(g, "Revenues", "CY2025")] = [row(821189, 23e9, "2025-12-31", "2025-01-01")]
    p = sec.annual_panel(2025, 2025, TODAY)
    assert p.loc[(821189, 2025), "capex"] == 6.2e9


def test_total_debt_reads_single_line_totals():
    # Trinity tags only a combined total; LKQ tags debt including finance leases.
    assert sec.total_debt({"debt_total": 5_442_500_000.0}) == 5_442_500_000.0
    assert sec.total_debt({"lt_debt": 100.0, "debt_total": 80.0}) == 100.0   # never double counts
    assert sec.total_debt({}) == 0.0


def test_business_section_reads_20f_item_4():
    body = "InMode designs radio-frequency aesthetic platforms sold to physicians. " * 40
    text = ("Item 4. Information on the Company 25\nItem 4A. Unresolved Staff Comments 40\n"
            f"PART I\nItem 4. Information on the Company\n{body}\nItem 4A. Unresolved Staff Comments\nNone.")
    out = sec.business_section(text)
    assert out.startswith("Item 4. Information on the Company") and "radio-frequency" in out
    assert "Unresolved" not in out


def test_june_fiscal_year_gets_its_own_year_end_balance_sheet(frames):
    # Stride-like company: fiscal year ends June 30, so there is no December balance sheet yet.
    g = "us-gaap"
    frames[(g, "NetIncomeLoss", "CY2026")] = [row(7, 300e6, "2026-06-30", "2025-07-01")]
    frames[(g, "Revenues", "CY2026")] = [row(7, 2.5e9, "2026-06-30", "2025-07-01")]
    frames[(g, "Assets", "CY2026Q2I")] = [row(7, 2.0e9, "2026-06-30")]
    frames[(g, "StockholdersEquity", "CY2026Q2I")] = [row(7, 1.4e9, "2026-06-30")]
    frames[(g, "Assets", "CY2026Q3I")] = [row(7, 2.1e9, "2026-09-30")]
    frames[(g, "StockholdersEquity", "CY2026Q3I")] = [row(7, 1.5e9, "2026-09-30")]
    p = sec.annual_panel(2026, 2026, TODAY)
    assert p.loc[(7, 2026), "assets"] == 2.0e9 and p.loc[(7, 2026), "equity"] == 1.4e9


def test_ttm_ignores_values_from_non_periodic_filings():
    facts = {"facts": {"us-gaap": {"NetIncomeLoss": {"units": {"USD": [
        {"start": "2025-01-01", "end": "2025-12-31", "val": 201_000_000, "form": "10-K", "filed": "2026-02-19"},
        {"start": "2025-01-01", "end": "2025-12-31", "val": 201, "form": "S-8", "filed": "2026-05-01"},
    ]}}}}}
    assert sec.ttm(facts, ["NetIncomeLoss"])["value"] == 201_000_000.0

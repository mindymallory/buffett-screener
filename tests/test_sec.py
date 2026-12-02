"""SEC layer tests against realistic copies of the SEC's JSON shapes (no network)."""
import datetime as dt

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

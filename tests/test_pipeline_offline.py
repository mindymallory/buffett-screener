"""End-to-end run of the monthly pipeline on synthetic companies, with every network call replaced."""
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from screener import run_monthly, sec
from tests.test_metrics_score import company, compounder, cyclical, diluter

REPO = Path(__file__).resolve().parent.parent


def synthetic_market(n=30, seed=4):
    rng = np.random.default_rng(seed)
    makers = [compounder, cyclical, diluter]
    panels, uni = [], []
    for i in range(1, n + 1):
        g = makers[i % 3]().copy()
        g[["revenue", "operating_income", "net_income", "ocf", "gross_profit"]] *= rng.uniform(0.6, 1.6)
        g["cik"] = i
        panels.append(g.reset_index().set_index(["cik", "year"]))
        uni.append({"ticker": f"T{i:02d}", "security_name": f"Test {i} Corp Common Stock", "exchange": "Nasdaq",
                    "financial_status": "N", "listing_ok": True, "cik": i, "sec_name": f"TEST {i} CORP"})
    prices = pd.DataFrame({"ticker": [u["ticker"] for u in uni], "price": rng.uniform(4, 40, n).round(2),
                           "price_date": "2026-12-01", "avg_dollar_volume_kusd": 900.0})
    return pd.DataFrame(uni), prices, pd.concat(panels).sort_index()


def test_monthly_run_writes_every_output(tmp_path, monkeypatch):
    shutil.copy(REPO / "config.toml", tmp_path / "config.toml")
    uni, prices, panel = synthetic_market()
    sub = {"name": "Test Corp", "sic": "3491", "sicDescription": "Industrial Valves", "category": "Smaller reporting company",
           "addresses": {"business": {"city": "Lafayette", "stateOrCountry": "IN", "stateOrCountryDescription": "IN"}},
           "formerNames": [], "filings": {"recent": {"accessionNumber": [], "filingDate": [], "form": [], "items": [],
                                                      "primaryDocument": [], "reportDate": []}}}
    monkeypatch.setattr(run_monthly, "ROOT", tmp_path)
    monkeypatch.setattr(run_monthly, "build_universe", lambda exchanges: uni.copy())
    monkeypatch.setattr(run_monthly, "fetch_prices", lambda tickers: prices[prices.ticker.isin(tickers)].copy())
    monkeypatch.setattr(sec, "annual_panel", lambda a, b, today: panel)
    monkeypatch.setattr(sec, "latest_balance_sheets", lambda today: pd.DataFrame())
    monkeypatch.setattr(sec, "submissions", lambda cik, max_age_days=30: sub)
    monkeypatch.setattr(sec, "company_facts", lambda cik, max_age_days=20: None)
    monkeypatch.setattr(sec, "business_excerpt", lambda s, cik, max_chars=12000: ("We make valves.", "10-K filed 2026-03-01"))

    month = pd.Timestamp.today().strftime("%Y-%m")
    stale = tmp_path / "shortlists" / month / "OLD.md"           # left over from an earlier run this month
    stale.parent.mkdir(parents=True)
    stale.write_text("stale dossier", encoding="utf-8")
    assert run_monthly.main(["--no-git", "--force"]) == 0
    assert not stale.exists()
    sl = json.loads((tmp_path / "shortlists" / month / "shortlist.json").read_text(encoding="utf-8"))
    assert sl["universe_screened"] == 30 and 0 < len(sl["candidates"]) <= 25
    assert sl["passed_basic_gates"] >= sl["eligible"] >= len(sl["candidates"])
    first = sl["candidates"][0]
    dossier_text = (tmp_path / "shortlists" / month / first["dossier"]).read_text(encoding="utf-8")
    assert "## Ten-year record" in dossier_text and "We make valves." in dossier_text
    assert "| T" in (tmp_path / "shortlists" / month / "README.md").read_text(encoding="utf-8")
    screened = pd.read_csv(tmp_path / "results" / month / "screened.csv")
    assert (screened["fail_reason"].fillna("") == "share count grew too fast").any()   # the diluters
    status = json.loads((tmp_path / "status" / "last_run.json").read_text(encoding="utf-8"))
    assert status["ok"] is True
    assert (tmp_path / "docs" / "index.md").exists()

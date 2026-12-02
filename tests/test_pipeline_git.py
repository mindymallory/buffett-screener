"""The monthly run's commit-and-push path, against a throwaway local 'GitHub' (a bare repo)."""
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd

from screener import run_monthly, sec
from tests.test_pipeline_offline import REPO, synthetic_market


def sh(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)


def test_first_run_of_a_month_commits_and_pushes(tmp_path, monkeypatch):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    sh("git", "init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    sh("git", "clone", "-q", str(remote), str(work), cwd=tmp_path)
    for k, v in (("user.name", "test"), ("user.email", "test@example.invalid")):
        sh("git", "config", k, v, cwd=work)
    shutil.copy(REPO / "config.toml", work / "config.toml")
    shutil.copy(REPO / ".gitignore", work / ".gitignore")
    sh("git", "add", ".", cwd=work)
    sh("git", "commit", "-q", "-m", "init", cwd=work)
    sh("git", "push", "-q", "-u", "origin", "main", cwd=work)

    uni, prices, panel = synthetic_market()
    sub = {"name": "Test Corp", "sic": "3491", "sicDescription": "Industrial Valves", "addresses": {
        "business": {"city": "Lafayette", "stateOrCountry": "IN"}}, "formerNames": [],
        "filings": {"recent": {"accessionNumber": [], "filingDate": [], "form": [], "items": [],
                               "primaryDocument": [], "reportDate": []}}}
    monkeypatch.setattr(run_monthly, "ROOT", work)
    monkeypatch.setattr(run_monthly, "build_universe", lambda exchanges: uni.copy())
    monkeypatch.setattr(run_monthly, "fetch_prices", lambda tickers: prices[prices.ticker.isin(tickers)].copy())
    monkeypatch.setattr(sec, "annual_panel", lambda a, b, today: panel)
    monkeypatch.setattr(sec, "latest_balance_sheets", lambda today: pd.DataFrame())
    monkeypatch.setattr(sec, "submissions", lambda cik, max_age_days=30: sub)
    monkeypatch.setattr(sec, "company_facts", lambda cik, max_age_days=20: None)
    monkeypatch.setattr(sec, "business_excerpt", lambda s, cik, max_chars=12000: ("We make valves.", "10-K"))

    assert run_monthly.main([]) == 0                      # no picks folder exists yet: must still commit
    month = pd.Timestamp.today().strftime("%Y-%m")
    log = subprocess.run(["git", "log", "--oneline", "origin/main"], cwd=work, capture_output=True, text=True).stdout
    assert f"Data run for {month}:" in log
    files = subprocess.run(["git", "ls-tree", "-r", "--name-only", "origin/main"], cwd=work,
                           capture_output=True, text=True).stdout
    assert f"shortlists/{month}/shortlist.json" in files and "docs/index.md" in files
    assert json.loads((work / "status" / "last_run.json").read_text(encoding="utf-8"))["ok"] is True
    assert run_monthly.main([]) == 0                      # second run the same month: nothing to do

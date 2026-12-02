import csv
import json

import pytest

from screener.publish_picks import PickError, publish


def make_month(root, month="2027-01", picks=None):
    candidates = [
        {"rank": i, "ticker": t, "company": f"{t} Inc.", "cik": 1000 + i, "price": 10.0 + i,
         "market_cap_musd": 300 + i, "score": 90 - i, "upside_3y": 0.30 + i / 100, "dossier": f"{t}.md"}
        for i, t in enumerate(["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"], start=1)
    ]
    sl = root / "shortlists" / month
    sl.mkdir(parents=True)
    (sl / "shortlist.json").write_text(json.dumps(
        {"month": month, "price_date": "2026-12-31", "candidates": candidates}), encoding="utf-8")
    (root / "reports").mkdir(exist_ok=True)
    (root / "reports" / f"{month}.md").write_text("# report", encoding="utf-8")
    picks = picks or [{"rank": i, "ticker": t, "one_liner": f"reason {t}"}
                      for i, t in enumerate(["CCC", "AAA", "EEE", "BBB", "FFF"], start=1)]
    (root / "reports" / f"{month}.picks.json").write_text(json.dumps(picks), encoding="utf-8")
    (root / "README.md").write_text(
        "# Title\n\n<!-- LATEST_PICKS_START -->\nold\n<!-- LATEST_PICKS_END -->\n\nFooter\n", encoding="utf-8")


def read_ledger(root):
    with (root / "picks" / "ledger.csv").open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_publish_writes_ledger_and_readme(tmp_path):
    make_month(tmp_path)
    rows = publish(tmp_path, "2027-01")
    assert [r["ticker"] for r in rows] == ["CCC", "AAA", "EEE", "BBB", "FFF"]
    ledger = read_ledger(tmp_path)
    assert len(ledger) == 5
    assert ledger[0]["ticker"] == "CCC" and float(ledger[0]["price_at_pick"]) == 13.0
    readme = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "old" not in readme and "Footer" in readme
    assert "| 1 | CCC Inc. | CCC | $13.00 | 87 | 33%/yr | reason CCC |" in readme
    assert "January 2027" in readme


def test_rerun_replaces_month_instead_of_duplicating(tmp_path):
    make_month(tmp_path)
    publish(tmp_path, "2027-01")
    publish(tmp_path, "2027-01")
    assert len(read_ledger(tmp_path)) == 5


def test_rejects_ticker_not_in_shortlist(tmp_path):
    make_month(tmp_path, picks=[{"rank": 1, "ticker": "ZZZ", "one_liner": "x"}])
    with pytest.raises(PickError, match="not in this month's shortlist"):
        publish(tmp_path, "2027-01")


def test_rejects_rank_gaps(tmp_path):
    make_month(tmp_path, picks=[{"rank": 1, "ticker": "AAA", "one_liner": "x"},
                                {"rank": 3, "ticker": "BBB", "one_liner": "y"}])
    with pytest.raises(PickError, match="Ranks must run"):
        publish(tmp_path, "2027-01")


def test_fewer_than_five_is_allowed(tmp_path):
    make_month(tmp_path, picks=[{"rank": 1, "ticker": "BBB", "one_liner": "only one worth it"}])
    assert len(publish(tmp_path, "2027-01")) == 1


def test_site_shows_latest_picks_and_report(tmp_path):
    make_month(tmp_path)
    publish(tmp_path, "2027-01")
    index = (tmp_path / "docs" / "index.md").read_text(encoding="utf-8")
    assert "## Latest five" in index and "| 1 | CCC Inc. | CCC |" in index
    assert "(reports/2027-01.html)" in index
    assert (tmp_path / "docs" / "reports" / "2027-01.md").read_text(encoding="utf-8").startswith("---")


def test_verdicts_and_compelling_below_prices_are_recorded(tmp_path):
    picks = [
        {"rank": 1, "ticker": "CCC", "verdict": "Fat Pitch", "buy_below": 14.5, "one_liner": "cheap moat"},
        {"rank": 2, "ticker": "AAA", "verdict": "worth a look", "buy_below": 8.0, "one_liner": "good, pricey"},
        {"rank": 3, "ticker": "EEE", "verdict": "pass for now", "buy_below": None, "one_liner": "best of the rest"},
    ]
    make_month(tmp_path, picks=picks)
    publish(tmp_path, "2027-01")
    ledger = read_ledger(tmp_path)
    assert [r["verdict"] for r in ledger] == ["fat pitch", "worth a look", "pass for now"]
    assert ledger[0]["buy_below"] == "14.5" and ledger[2]["buy_below"] == ""
    readme = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "**Fat pitches this month: 1.**" in readme
    assert "| 1 | CCC Inc. | CCC | Fat pitch | $13.00 | $14.50 | 87 | cheap moat |" in readme
    assert "| 3 | EEE Inc. | EEE | Pass for now | $15.00 | n/a |" in readme


def test_rejects_unknown_verdict(tmp_path):
    make_month(tmp_path, picks=[{"rank": 1, "ticker": "AAA", "verdict": "strong buy", "one_liner": "x"}])
    with pytest.raises(PickError, match="verdict must be one of"):
        publish(tmp_path, "2027-01")

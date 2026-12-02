"""Track-record tests: one offline check of the arithmetic, one live check against Yahoo."""
import csv
import datetime as dt

import pandas as pd
import pytest

from screener import track


def test_compute_returns_and_benchmarks_offline():
    idx = pd.to_datetime(["2025-12-01", "2025-12-02", "2026-06-01", "2026-12-01"])
    prices = pd.DataFrame({"AAA": [10, 10, 12, 15], "IWM": [200, 202, 210, 220], "SPY": [600, 600, 630, 660]}, index=idx)
    ledger = [{"month": "2025-12", "rank": "1", "ticker": "AAA", "company": "AAA Inc.", "price_date": "2025-12-02"},
              {"month": "2025-12", "rank": "2", "ticker": "GONE", "company": "Gone Corp", "price_date": "2025-12-02"}]
    perf = track.compute(ledger, prices).set_index("ticker")
    assert perf.loc["AAA", "return"] == pytest.approx(0.5)
    assert perf.loc["AAA", "iwm"] == pytest.approx(220 / 202 - 1)
    assert perf.loc["AAA", "annualized"] == pytest.approx(1.5 ** (365 / 364) - 1)
    md = track.to_markdown(perf.reset_index(), dt.date(2026, 12, 2))
    assert "No current price for: GONE" in md and "| 2025-12 | 1 | AAA | AAA Inc. | +50% |" in md


def test_update_with_live_prices(tmp_path):
    (tmp_path / "picks").mkdir()
    with (tmp_path / "picks" / "ledger.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["month", "rank", "ticker", "company", "price_date"])
        w.writeheader()
        w.writerow({"month": "2025-12", "rank": 1, "ticker": "CALM", "company": "Cal-Maine Foods", "price_date": "2025-12-01"})
        w.writerow({"month": "2025-12", "rank": 2, "ticker": "WABC", "company": "Westamerica", "price_date": "2025-12-01"})
    out = track.update(tmp_path, dt.date(2026, 12, 2))
    text = out.read_text(encoding="utf-8")
    assert "| 2025-12 | 1 | CALM | Cal-Maine Foods |" in text
    assert "| All picks | 2 |" in text
    assert "The 50%-a-year test:** 2 picks" in text

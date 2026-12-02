"""Record a month's picks: validate them, add them to the ledger, refresh the README and the web page.

The monthly judgment routine runs this after writing reports/<month>.picks.json:

    python3 -m screener.publish_picks 2027-01

Standard library only, so it runs in any sandbox without installs.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER_FIELDS = [
    "month", "rank", "ticker", "company", "cik", "price_date",
    "price_at_pick", "verdict", "buy_below", "score", "upside_3y", "one_liner",
]
VERDICTS = ("fat pitch", "worth a look", "pass for now")
START = "<!-- LATEST_PICKS_START -->"
END = "<!-- LATEST_PICKS_END -->"
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]


class PickError(ValueError):
    """Raised when the picks file is unusable; the message says how to fix it."""


def month_label(month: str) -> str:
    year, mon = month.split("-")
    return f"{MONTH_NAMES[int(mon) - 1]} {year}"


def load_inputs(root: Path, month: str) -> tuple[list[dict], dict]:
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise PickError(f"Month must look like 2027-01, got {month!r}.")
    shortlist_path = root / "shortlists" / month / "shortlist.json"
    picks_path = root / "reports" / f"{month}.picks.json"
    report_path = root / "reports" / f"{month}.md"
    for p in (shortlist_path, picks_path, report_path):
        if not p.exists():
            raise PickError(f"Missing {p.relative_to(root).as_posix()}.")
    shortlist = json.loads(shortlist_path.read_text(encoding="utf-8"))
    picks = json.loads(picks_path.read_text(encoding="utf-8"))
    return picks, shortlist


def validate(picks: list[dict], shortlist: dict) -> list[dict]:
    if not isinstance(picks, list) or not 1 <= len(picks) <= 5:
        raise PickError("The picks file must be a JSON list of one to five objects.")
    by_ticker = {c["ticker"].upper(): c for c in shortlist["candidates"]}
    seen, rows = set(), []
    for i, p in enumerate(sorted(picks, key=lambda x: x.get("rank", 99)), start=1):
        ticker = str(p.get("ticker", "")).strip().upper()
        if p.get("rank") != i:
            raise PickError(f"Ranks must run 1 to {len(picks)} with no gaps; problem at {ticker or 'entry ' + str(i)}.")
        if ticker not in by_ticker:
            raise PickError(f"{ticker} is not in this month's shortlist.")
        if ticker in seen:
            raise PickError(f"{ticker} appears twice.")
        seen.add(ticker)
        one_liner = " ".join(str(p.get("one_liner", "")).split())
        if not one_liner:
            raise PickError(f"{ticker} needs a one_liner.")
        if len(one_liner) > 200:
            raise PickError(f"{ticker}'s one_liner is {len(one_liner)} characters; keep it under 200.")
        verdict = " ".join(str(p.get("verdict") or "").lower().split())
        if verdict and verdict not in VERDICTS:
            raise PickError(f"{ticker}'s verdict must be one of: {', '.join(VERDICTS)}.")
        buy_below = p.get("buy_below")
        if buy_below in (None, ""):
            buy_below = ""
        else:
            try:
                buy_below = round(float(buy_below), 2)
            except (TypeError, ValueError):
                raise PickError(f"{ticker}'s buy_below must be a price or null.") from None
            if buy_below <= 0:
                raise PickError(f"{ticker}'s buy_below must be positive.")
        c = by_ticker[ticker]
        rows.append({
            "month": shortlist["month"],
            "rank": i,
            "ticker": ticker,
            "company": c["company"],
            "cik": c["cik"],
            "price_date": shortlist["price_date"],
            "price_at_pick": c["price"],
            "verdict": verdict,
            "buy_below": buy_below,
            "score": c["score"],
            "upside_3y": c["upside_3y"],
            "one_liner": one_liner,
        })
    return rows


def write_ledger(root: Path, month: str, rows: list[dict]) -> Path:
    path = root / "picks" / "ledger.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            existing = [r for r in csv.DictReader(f) if r["month"] != month]
    all_rows = existing + rows
    all_rows.sort(key=lambda r: (r["month"], int(r["rank"])))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS)
        w.writeheader()
        w.writerows(all_rows)
    return path


def picks_table(month: str, rows: list[dict]) -> str:
    labeled = any(r.get("verdict") for r in rows)
    lines = [f"**{month_label(month)}** ([full report](reports/{month}.md)), prices as of {rows[0]['price_date']}:", ""]
    if labeled:
        n = sum(1 for r in rows if r.get("verdict") == "fat pitch")
        lines += [f"**Fat pitches this month: {n}.** Buffett's base rate is three or four a year, "
                  "so most months have none.", ""]
        lines += ["| # | Company | Ticker | Verdict | Price at pick | Compelling below | Score | Why |",
                  "|---|---|---|---|---|---|---|---|"]
    else:
        lines += ["| # | Company | Ticker | Price at pick | Score | Upside if things go right | Why |",
                  "|---|---|---|---|---|---|---|"]
    for r in rows:
        price = f"${float(r['price_at_pick']):,.2f}"
        if labeled:
            below = f"${float(r['buy_below']):,.2f}" if r.get("buy_below") not in (None, "") else "n/a"
            lines.append(f"| {r['rank']} | {r['company']} | {r['ticker']} | {(r.get('verdict') or '').capitalize()} "
                         f"| {price} | {below} | {float(r['score']):.0f} | {r['one_liner']} |")
        else:
            upside = f"{float(r['upside_3y']):.0%}/yr" if r["upside_3y"] not in (None, "") else "n/a"
            lines.append(f"| {r['rank']} | {r['company']} | {r['ticker']} | {price} "
                         f"| {float(r['score']):.0f} | {upside} | {r['one_liner']} |")
    return "\n".join(lines)


def update_readme(root: Path, month: str, rows: list[dict]) -> Path:
    path = root / "README.md"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = f"{START}\n{picks_table(month, rows)}\n{END}"
    if START in text and END in text:
        before, rest = text.split(START, 1)
        _, after = rest.split(END, 1)
        text = before + block + after
    else:
        text = text.rstrip() + "\n\n## Latest picks\n\n" + block + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def _front_matter(title: str) -> str:
    return f'---\ntitle: "{title}"\n---\n\n'


def build_site(root: Path) -> Path:
    """Rebuild docs/ (the GitHub Pages site): latest picks, every monthly report, the track record."""
    docs = root / "docs"
    (docs / "reports").mkdir(parents=True, exist_ok=True)
    (docs / "_config.yml").write_text(
        "title: Buffett Screener\n"
        "description: Five candidates a month for Mindy's own research. Not investment advice.\n",
        encoding="utf-8")
    for report in sorted((root / "reports").glob("*.md")):
        month = report.stem
        body = report.read_text(encoding="utf-8")
        (docs / "reports" / report.name).write_text(
            _front_matter(f"Buffett screener: {month_label(month)}") + "{% raw %}\n" + body + "\n{% endraw %}\n",
            encoding="utf-8")

    ledger_path = root / "picks" / "ledger.csv"
    rows = []
    if ledger_path.exists():
        with ledger_path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    lines = [_front_matter("Buffett Screener").rstrip(), ""]
    if not rows:
        lines += ["No picks yet. The first monthly report will appear here."]
    else:
        months = sorted({r["month"] for r in rows}, reverse=True)
        latest = [r for r in rows if r["month"] == months[0]]
        lines += ["## Latest five", "", "{% raw %}", picks_table(months[0], latest).replace(
            f"(reports/{months[0]}.md)", f"(reports/{months[0]}.html)"), "{% endraw %}", ""]
        perf = root / "picks" / "performance.md"
        if perf.exists():
            lines += ["## Track record", "", "{% raw %}", perf.read_text(encoding="utf-8").strip(), "{% endraw %}", ""]
        lines += ["## Past months", ""]
        lines += [f"- [{month_label(m)}](reports/{m}.html): " + ", ".join(r["ticker"] for r in rows if r["month"] == m)
                  for m in months]
    lines += ["", "_Research leads for Mindy's own due diligence, not investment advice._", ""]
    (docs / "index.md").write_text("\n".join(lines), encoding="utf-8")
    return docs


def publish(root: Path, month: str) -> list[dict]:
    picks, shortlist = load_inputs(root, month)
    rows = validate(picks, shortlist)
    write_ledger(root, month, rows)
    update_readme(root, month, rows)
    build_site(root)
    return rows


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: python3 -m screener.publish_picks YYYY-MM")
        return 2
    try:
        rows = publish(ROOT, argv[1])
    except PickError as e:
        print(f"ERROR: {e}")
        return 1
    print(f"Recorded {len(rows)} picks for {argv[1]}: " + ", ".join(r["ticker"] for r in rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

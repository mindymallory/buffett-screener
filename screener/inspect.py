"""Show the raw SEC values behind a company's numbers, to explain anything that looks odd.

    python -m screener.inspect VC LOPE
    python -m screener.inspect VC --fields net_income,revenue

For each field it lists every alternative XBRL tag the screener considers, year by year,
from the SEC frames, then the company's own annual 10-K facts for the same tags.
"""
from __future__ import annotations

import argparse
import datetime as dt

from . import sec
from .run_monthly import load_env
from .universe import load_sec_tickers


def _fmt(d: dict | None) -> str:
    if not d:
        return "-"
    span = f"{d.get('start', '')}..{d.get('end', '')}"
    return f"{d['val']:>18,.0f}  {span}  accn {d.get('accn', '')}"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="+")
    ap.add_argument("--fields", default="net_income,revenue,operating_income,eps_diluted,shares_diluted")
    ap.add_argument("--years", type=int, default=6)
    ap.add_argument("--debt", action="store_true",
                    help="list every debt-like balance-sheet tag in the company's latest 10-K/20-F instead")
    args = ap.parse_args(argv)
    if args.debt:
        return show_debt_tags(args.tickers)
    load_env()
    today = dt.date.today()
    tick = load_sec_tickers().set_index("ticker")
    for t in args.tickers:
        t = t.upper()
        if t not in tick.index:
            print(f"{t}: not in the SEC ticker list")
            continue
        cik = int(tick.loc[t, "cik"])
        print(f"\n===== {t}  CIK {cik}  {tick.loc[t, 'sec_name']} =====")
        for field in args.fields.split(","):
            unit = sec.UNITS.get(field, "USD")
            for tag in sec.DURATION.get(field, []):
                print(f"-- frames  {field} <- {tag} ({unit})")
                for year in range(today.year - args.years, today.year + 1):
                    rows = [d for d in sec.fetch_frame("us-gaap", tag, unit, f"CY{year}", today) if int(d["cik"]) == cik]
                    if rows:
                        print(f"   CY{year}: {_fmt(rows[0])}")
        facts = sec.company_facts(cik) or {}
        gaap = facts.get("facts", {}).get("us-gaap", {})
        for field in args.fields.split(","):
            unit = sec.UNITS.get(field, "USD")
            for tag in sec.DURATION.get(field, []):
                items = gaap.get(tag, {}).get("units", {}).get(unit, [])
                annual = [x for x in items if x.get("form") == "10-K" and x.get("fp") == "FY" and x.get("start")]
                annual = sorted(annual, key=lambda x: (x["end"], x.get("filed", "")))[-8:]
                if annual:
                    print(f"-- 10-K facts  {field} <- {tag}")
                    for x in annual:
                        print(f"   {x['start']}..{x['end']} {x['val']:>18,.0f}  filed {x.get('filed')}  frame {x.get('frame', '')}")


DEBT_LIKE = ("Debt", "Notes", "Borrowing", "LineOfCredit", "Loan", "Lease")
FLOW_WORDS = ("Payments", "Proceeds", "Repayments", "Repayment", "Issuance", "Interest", "Expense", "Amortization")


def show_debt_tags(tickers: list[str]) -> None:
    """Debt-like instant values from each company's latest annual report, largest first."""
    load_env()
    tick = load_sec_tickers().set_index("ticker")
    for t in (x.upper() for x in tickers):
        if t not in tick.index:
            print(f"{t}: not in the SEC ticker list")
            continue
        cik = int(tick.loc[t, "cik"])
        gaap = (sec.company_facts(cik) or {}).get("facts", {}).get("us-gaap", {})
        rows = []
        for tag, body in gaap.items():
            if not any(w in tag for w in DEBT_LIKE) or any(w in tag for w in FLOW_WORDS):
                continue
            vals = [x for x in body.get("units", {}).get("USD", [])
                    if "start" not in x and x.get("form") in ("10-K", "20-F", "40-F")]
            if vals:
                last = max(vals, key=lambda x: (x["end"], x.get("filed", "")))
                rows.append((last["end"], float(last["val"]), tag))
        latest_end = max((r[0] for r in rows), default="")
        print(f"\n===== {t}  CIK {cik}: debt-like tags at {latest_end} =====")
        in_screen = {tag for tags in sec.INSTANT.values() for tag in tags}
        for end, val, tag in sorted((r for r in rows if r[0] == latest_end), key=lambda r: -abs(r[1])):
            print(f"   {val:>18,.0f}  {tag}{'   <- used by the screener' if tag in in_screen else ''}")


if __name__ == "__main__":
    main()

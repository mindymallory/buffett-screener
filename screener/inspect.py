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
    args = ap.parse_args(argv)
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


if __name__ == "__main__":
    main()

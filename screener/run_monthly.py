"""The monthly data run: screen, score, shortlist, write dossiers, update the track record, push.

GitHub Actions (.github/workflows/monthly-data.yml) runs this on days 1-7 of each month.
It does real work only until the month's shortlist exists, so a failed run is simply
retried the next day. The Claude routine then judges the shortlist in the cloud.
It also runs anywhere else with SEC_USER_AGENT set:

    python -m screener.run_monthly            # normal run
    python -m screener.run_monthly --force    # rerun this month even if a shortlist exists
    python -m screener.run_monthly --limit 300 --no-git   # quick test on a sample, no commit
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pandas as pd

from . import dossier, metrics, score, sec, track
from .prices import fetch_prices
from .publish_picks import build_site
from .universe import build_universe

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("screener")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def load_config() -> dict:
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)


def setup_logging(today: dt.date) -> Path:
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    for old in logs.glob("*.log"):
        if old.stat().st_mtime < time.time() - 120 * 86400:
            old.unlink(missing_ok=True)
    path = logs / f"{today.isoformat()}.log"
    handlers = [logging.FileHandler(path, encoding="utf-8")]
    if sys.stdout is not None:  # pyw has no console
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers, force=True)
    for noisy in ("yfinance", "peewee", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.CRITICAL)
    return path


def load_env() -> None:
    """SEC_USER_AGENT may live in a git-ignored .env file next to config.toml."""
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    # A Windows user variable set with `setx` reaches new processes, but not ones whose parent
    # started earlier (a long-running app). Read it from the registry in that case.
    if sys.platform == "win32" and not os.environ.get("SEC_USER_AGENT"):
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value, _ = winreg.QueryValueEx(key, "SEC_USER_AGENT")
            if value:
                os.environ["SEC_USER_AGENT"] = str(value)
        except OSError:
            pass


def git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, creationflags=NO_WINDOW)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout.strip()


def clean_name(security_name: str) -> str:
    name = re.sub(r"\s*-?\s*(Class [A-Z] )?(Common Stock|Ordinary Shares|Common Shares|Capital Stock|Class [A-C] Shares).*$",
                  "", security_name or "", flags=re.I)
    return name.strip(" -,") or security_name


def write_status(ok: bool, month: str, message: str, extra: dict | None = None) -> bool:
    """Record the outcome for the cloud routine. Returns False when it repeats the previous outcome."""
    path = ROOT / "status" / "last_run.json"
    path.parent.mkdir(exist_ok=True)
    previous = {}
    if path.exists():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            previous = {}
    path.write_text(json.dumps({
        "month": month, "ok": ok, "message": message,
        "finished_at": dt.datetime.now().isoformat(timespec="seconds"), **(extra or {})}, indent=1), encoding="utf-8")
    return (previous.get("month"), previous.get("ok"), previous.get("message")) != (month, ok, message)


TTM_FIELDS = {"revenue": ("revenue", "USD"), "operating_income": ("operating_income", "USD"),
              "net_income": ("net_income", "USD"), "ocf": ("ocf", "USD"), "capex": ("capex", "USD"),
              "eps_diluted": ("eps_diluted", "USD-per-shares")}


def screen(cfg: dict, today: dt.date, limit: int | None = None) -> dict:
    """Run the whole screen and return everything the writers need."""
    t0 = time.time()
    uni = build_universe(cfg["universe"]["exchanges"])
    if limit:
        uni = uni.sample(min(limit, len(uni)), random_state=1)
    log.info("Universe: %d listed common stocks with SEC filings", len(uni))

    px = fetch_prices(uni["ticker"].tolist())
    uni = uni.merge(px, on="ticker", how="left")
    # One ticker per company: the most traded class.
    uni = uni.sort_values("avg_dollar_volume_kusd", ascending=False, na_position="last").drop_duplicates("cik")
    uni["company"] = uni["security_name"].map(clean_name)
    coverage = uni["price"].notna().mean()
    log.info("Prices for %d of %d companies (%.0fs)", uni["price"].notna().sum(), len(uni), time.time() - t0)
    if coverage < cfg["universe"].get("min_price_coverage", 0.85):
        raise RuntimeError(f"Yahoo returned prices for only {coverage:.0%} of companies (throttled?); "
                           "the next scheduled run will retry.")

    panel = sec.annual_panel(today.year - 12, today.year, today)
    bs = sec.latest_balance_sheets(today)
    log.info("SEC panel: %d company-years; latest balance sheets for %d companies (%.0fs)",
             len(panel), len(bs), time.time() - t0)

    ciks = set(uni["cik"]) & set(panel.index.get_level_values(0))
    groups = {cik: g.droplevel(0) for cik, g in panel[panel.index.get_level_values(0).isin(ciks)].groupby(level=0)}
    rows = {}
    for _, u in uni.iterrows():
        g = groups.get(u["cik"])
        if g is None:
            continue
        latest = bs.loc[u["cik"]] if u["cik"] in bs.index else None
        rows[u["cik"]] = metrics.company_metrics(g, latest, u["price"], cfg["valuation"], today)
    m = pd.DataFrame.from_dict(rows, orient="index")
    df = uni.set_index("cik").join(m, how="inner")
    log.info("Metrics for %d companies (%.0fs)", len(df), time.time() - t0)

    df = score.apply_basic_gates(df, cfg, today)
    passed = df[df["fail_reason"] == ""].copy()
    log.info("Passed quality and size gates: %d", len(passed))

    profiles, flag_map = {}, {}
    for cik in passed.index:
        sub = sec.submissions(int(cik))
        if not sub:
            continue
        profiles[cik] = sec.profile(sub)
        flag_map[cik] = sec.red_flags(sub, today, cfg["exclusions"]["spac_lookback_years"])
    prof = pd.DataFrame.from_dict(profiles, orient="index")
    passed = passed.join(prof, how="left")
    passed["flags"] = [flag_map.get(c, []) for c in passed.index]
    passed["fail_reason"] = [score.industry_exclusion(r.get("sic"), r.get("rnd_to_revenue"), r["flags"], cfg)
                             for _, r in passed.iterrows()]
    df.loc[passed.index, "fail_reason"] = passed["fail_reason"]
    eligible = passed[passed["fail_reason"] == ""].copy()
    log.info("Eligible after industry and red-flag exclusions: %d (%.0fs)", len(eligible), time.time() - t0)

    scored = score.score(eligible, cfg["weights"])
    short = score.shortlist(scored, cfg)
    log.info("Shortlisted %d", len(short))
    return {"universe": uni, "screened": df, "scored": scored, "short": short, "panel": panel,
            "n_passed_gates": int(len(passed))}


def build_dossiers(res: dict, cfg: dict, month: str) -> dict[str, str]:
    out = {}
    tax = cfg["valuation"]["tax_rate"]
    oldest = (dt.date.today() - dt.timedelta(days=460)).isoformat()  # older "recent" figures are worse than none
    for cik, r in res["short"].iterrows():
        cik = int(cik)
        facts = sec.company_facts(cik)
        ttm = {}
        for key, (field, unit) in TTM_FIELDS.items():
            t = sec.ttm(facts, sec.DURATION[field], unit) if facts else None
            if t and t["end"] >= oldest:
                ttm[key] = t
        sub = sec.submissions(cik) or {}
        try:
            excerpt, source = sec.business_excerpt(sub, cik)
        except Exception as e:  # noqa: BLE001  a bad 10-K shouldn't sink the run
            excerpt, source = "", f"10-K could not be read ({e})"
        hist = metrics.history_table(res["panel"].loc[cik], tax) if cik in res["panel"].index.get_level_values(0) else None
        out[r["ticker"]] = dossier.dossier_markdown(r, hist, ttm, excerpt, source, len(res["scored"]), cfg, month)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="rerun even if this month's shortlist exists")
    ap.add_argument("--limit", type=int, help="screen only a random sample of this many tickers (testing)")
    ap.add_argument("--no-git", action="store_true", help="don't pull, commit, or push")
    args = ap.parse_args(argv)

    today = dt.date.today()
    month = today.strftime("%Y-%m")
    log_path = setup_logging(today)
    load_env()
    lock = ROOT / "status" / "run.lock"
    lock.parent.mkdir(exist_ok=True)
    if lock.exists() and time.time() - lock.stat().st_mtime < 6 * 3600:
        log.info("Another run is in progress (lock file %s); exiting.", lock)
        return 0
    lock.write_text(str(os.getpid()), encoding="utf-8")
    try:
        if not args.no_git:
            git("pull", "--rebase", "--autostash", "--quiet")
        if (ROOT / "shortlists" / month / "shortlist.json").exists() and not args.force:
            log.info("Shortlist for %s already exists; nothing to do.", month)
            return 0
        cfg = load_config()
        log.info("Monthly data run for %s starting (log %s)", month, log_path)
        res = screen(cfg, today, args.limit)
        short = res["short"]
        if short.empty:
            raise RuntimeError("No company passed every gate; check the log before trusting this month's data.")
        dossiers = build_dossiers(res, cfg, month)
        price_date = res["universe"]["price_date"].mode().iloc[0]
        meta = {"generated_at": dt.datetime.now().isoformat(timespec="seconds"), "price_date": price_date,
                "universe_screened": int(len(res["screened"])),
                "passed_basic_gates": res["n_passed_gates"],
                "eligible": int(len(res["scored"])), "min_upside_3y": cfg["shortlist"]["min_upside_3y"],
                "sample_limit": args.limit}
        dossier.write_outputs(ROOT, month, res["screened"], res["scored"], short, dossiers, meta)
        try:
            track.update(ROOT, today)
        except Exception as e:  # noqa: BLE001  the track record is nice to have, not essential
            log.warning("Track record update failed: %s", e)
        build_site(ROOT)
        summary = f"{meta['universe_screened']} screened, {meta['eligible']} eligible, {len(short)} shortlisted"
        write_status(True, month, summary, {"shortlisted": len(short)})
        log.info("Data run complete: %s", summary)
        if not args.no_git:
            outputs = [p for p in ("results", "shortlists", "status/last_run.json", "picks", "docs") if (ROOT / p).exists()]
            git("add", *outputs)  # "picks" only exists once a month has been judged
            git("commit", "-q", "-m", f"Data run for {month}: {summary}")
            if subprocess.run(["git", "push", "-q"], cwd=ROOT, creationflags=NO_WINDOW).returncode != 0:
                git("pull", "--rebase", "--autostash", "--quiet")
                git("push", "-q")
            log.info("Pushed to GitHub.")
        return 0
    except Exception as e:  # noqa: BLE001
        log.exception("Monthly run failed")
        changed = write_status(False, month, f"{type(e).__name__}: {e}")
        if changed and not args.no_git:  # don't push the same failure every day
            try:
                git("add", "status/last_run.json")
                git("commit", "-q", "-m", f"Data run for {month} failed", check=False)
                git("push", "-q", check=False)
            except Exception:  # noqa: BLE001
                pass
        return 1
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())

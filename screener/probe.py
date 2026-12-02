"""Check whether Yahoo serves prices to this machine at full scale. Used to test GitHub's servers.

    python -m screener.probe
"""
import logging
import time

from .prices import fetch_prices
from .universe import load_listings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for noisy in ("yfinance", "peewee", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.CRITICAL)
    t = time.time()
    tickers = load_listings()["ticker"].tolist()
    px = fetch_prices(tickers)
    print(f"Yahoo returned prices for {len(px)} of {len(tickers)} tickers in {time.time() - t:.0f}s")
    print(px["price_date"].value_counts().head(3).to_string())
    if len(px) < 0.8 * len(tickers):
        raise SystemExit("Too many tickers missing; Yahoo may be throttling this machine.")


if __name__ == "__main__":
    main()

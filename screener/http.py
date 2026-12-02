"""Polite HTTP: per-host throttling, retries with backoff, and a gzip JSON cache on disk.

The SEC asks every automated client to identify itself with a contact email in the
User-Agent header and to stay under 10 requests a second. The email comes from the
SEC_USER_AGENT environment variable; nothing is hard-coded.
"""
from __future__ import annotations

import gzip
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "cache"
SEC_MIN_INTERVAL = 0.14  # about 7 requests a second, under the SEC's 10/s limit
RETRY_CODES = {403, 429, 500, 502, 503, 504}  # the SEC answers 403 when throttling

_last_call: dict[str, float] = {}
_lock = threading.Lock()


class HttpError(RuntimeError):
    """A request failed for good; the message names the URL."""


def sec_user_agent() -> str:
    ua = (os.environ.get("SEC_USER_AGENT") or "").strip()
    if "@" not in ua:
        raise HttpError(
            "The SEC requires a contact email in the User-Agent header. "
            "Set the SEC_USER_AGENT environment variable, for example 'Jane Doe jane@example.com'."
        )
    return ua


def _throttle(host: str, min_interval: float) -> None:
    if min_interval <= 0:
        return
    with _lock:
        wait = _last_call.get(host, 0.0) + min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()


def get(url: str, *, headers: dict | None = None, timeout: float = 90, retries: int = 4,
        min_interval: float = 0.0) -> bytes | None:
    """Fetch a URL and return the body. Returns None for 404. Raises HttpError when retries run out."""
    host = urllib.parse.urlsplit(url).netloc
    hdrs = {"Accept-Encoding": "gzip", **(headers or {})}
    last_error = ""
    for attempt in range(retries + 1):
        _throttle(host, min_interval)
        req = urllib.request.Request(url, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code not in RETRY_CODES:
                raise HttpError(f"HTTP {e.code} for {url}") from e
            last_error = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_error = str(e)
        if attempt < retries:
            time.sleep(min(60.0, 2.0 * 2 ** attempt))
    raise HttpError(f"Gave up on {url} after {retries + 1} tries ({last_error}).")


def _read_cache(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        obj = json.load(f)
    return None if isinstance(obj, dict) and obj.get("__missing__") else obj


def _write_cache(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump({"__missing__": True} if obj is None else obj, f)
    tmp.replace(path)


def cache_is_fresh(path: Path, max_age_days: float | None) -> bool:
    if not path.exists():
        return False
    if max_age_days is None:
        return True
    return (time.time() - path.stat().st_mtime) < max_age_days * 86400


def sec_json(url: str, cache_file: Path | None = None, max_age_days: float | None = None):
    """GET JSON from sec.gov with the required User-Agent, cached on disk. None means the SEC has no such file."""
    if cache_file is not None and cache_is_fresh(cache_file, max_age_days):
        return _read_cache(cache_file)
    data = get(url, headers={"User-Agent": sec_user_agent()}, min_interval=SEC_MIN_INTERVAL)
    obj = None if data is None else json.loads(data)
    if cache_file is not None:
        _write_cache(cache_file, obj)
    return obj


def sec_bytes(url: str) -> bytes | None:
    """GET a raw document (for example a 10-K) from sec.gov with the required User-Agent."""
    return get(url, headers={"User-Agent": sec_user_agent()}, min_interval=SEC_MIN_INTERVAL)

"""Picks which warehouse file the dashboard reads.

The daily GitHub Action (.github/workflows/refresh-data.yml) publishes the
refreshed db as a release asset rather than committing it, so git history
doesn't grow by a full copy of the db every day. The dashboard downloads
that asset into a local cache and reads whichever of the cache and the
local data/market.db has the more recent prices -- so a hosted copy gets
the nightly data, and a local run after a manual backfill still shows your
own newer data.
"""

import logging
import os
import sqlite3
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
LOCAL_DB = ROOT / "data" / "market.db"
CACHE_DB = ROOT / "data" / "market_latest.db"  # gitignored via data/*.db

DEFAULT_URL = "https://github.com/Selclouth/market-warehouse/releases/download/data-latest/market.db"
# Set MARKET_DB_URL="" to turn downloading off.
REMOTE_URL = os.environ.get("MARKET_DB_URL", DEFAULT_URL)
MAX_AGE_SECONDS = 6 * 3600

logger = logging.getLogger(__name__)


def latest_date(path: Path) -> str | None:
    """Most recent price date in a db file, or None if it's missing/unreadable."""
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute("SELECT MAX(date) FROM daily_prices").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def refresh_cache(url: str, dest: Path, max_age: float = MAX_AGE_SECONDS, now: float | None = None) -> None:
    """Download `url` to `dest` unless `dest` is younger than `max_age`.
    Failures are logged and leave any existing cache untouched."""
    now = time.time() if now is None else now
    if not url or (dest.exists() and now - dest.stat().st_mtime < max_age):
        return
    tmp = dest.with_suffix(".download")
    try:
        with requests.get(url, stream=True, timeout=30) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        if latest_date(tmp) is None:
            raise ValueError("downloaded file is not a readable warehouse db")
        os.replace(tmp, dest)  # atomic, so a reader never sees a half-written file
    except Exception as e:
        logger.warning("Could not refresh %s from %s: %s", dest.name, url, e)
        tmp.unlink(missing_ok=True)


def pick_newest(candidates: list[Path]) -> Path:
    """The candidate with the latest price date; earlier entries win ties."""
    best, best_date = None, None
    for path in candidates:
        d = latest_date(path)
        if d is not None and (best_date is None or d > best_date):
            best, best_date = path, d
    if best is None:
        raise FileNotFoundError(f"No readable warehouse db among {[str(p) for p in candidates]}")
    return best


def resolve_db() -> Path:
    refresh_cache(REMOTE_URL, CACHE_DB)
    return pick_newest([LOCAL_DB, CACHE_DB])


if __name__ == "__main__":
    # Prints a db file's latest price date (used by the refresh workflow).
    import sys

    print(latest_date(Path(sys.argv[1])))

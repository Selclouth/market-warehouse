import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import data_source
from data_source import latest_date, pick_newest, refresh_cache
from quality import blocking_findings

SCHEMA = (Path(__file__).resolve().parent.parent / "sql" / "schema.sql").read_text()


def make_db(path: Path, last_date: str | None) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    if last_date:
        conn.execute("INSERT INTO securities (symbol, name) VALUES ('AAPL', 'Apple')")
        conn.execute(
            "INSERT INTO daily_prices VALUES ('AAPL', ?, 1, 1, 1, 1, 1)", (last_date,)
        )
    conn.commit()
    conn.close()
    return path


def fake_response(content: bytes):
    r = MagicMock()
    r.__enter__.return_value = r
    r.iter_content.return_value = [content]
    return r


def test_latest_date(tmp_path):
    assert latest_date(make_db(tmp_path / "a.db", "2026-12-01")) == "2026-12-01"
    assert latest_date(tmp_path / "missing.db") is None
    (tmp_path / "junk.db").write_bytes(b"not sqlite")
    assert latest_date(tmp_path / "junk.db") is None


def test_pick_newest_prefers_latest_date_then_earlier_on_tie(tmp_path):
    old = make_db(tmp_path / "old.db", "2026-11-20")
    new = make_db(tmp_path / "new.db", "2026-12-09")
    same = make_db(tmp_path / "same.db", "2026-11-20")

    assert pick_newest([old, new]) == new
    assert pick_newest([new, old]) == new
    assert pick_newest([old, same]) == old
    assert pick_newest([tmp_path / "missing.db", old]) == old
    with pytest.raises(FileNotFoundError):
        pick_newest([tmp_path / "missing.db"])


def test_refresh_cache_downloads_valid_db(tmp_path):
    payload = make_db(tmp_path / "remote.db", "2026-12-09").read_bytes()
    dest = tmp_path / "cache.db"

    with patch.object(data_source.requests, "get", return_value=fake_response(payload)):
        refresh_cache("https://example/db", dest)

    assert latest_date(dest) == "2026-12-09"


def test_refresh_cache_skips_when_cache_is_fresh(tmp_path):
    dest = make_db(tmp_path / "cache.db", "2026-12-01")

    with patch.object(data_source.requests, "get") as get:
        refresh_cache("https://example/db", dest, max_age=3600, now=dest.stat().st_mtime + 60)

    get.assert_not_called()


def test_refresh_cache_keeps_old_cache_on_bad_download(tmp_path):
    dest = make_db(tmp_path / "cache.db", "2026-12-01")

    with patch.object(data_source.requests, "get", return_value=fake_response(b"<html>error</html>")):
        refresh_cache("https://example/db", dest, max_age=0)

    assert latest_date(dest) == "2026-12-01"
    assert not dest.with_suffix(".download").exists()


def test_refresh_cache_disabled_with_empty_url(tmp_path):
    with patch.object(data_source.requests, "get") as get:
        refresh_cache("", tmp_path / "cache.db")
    get.assert_not_called()


def test_blocking_findings_only_flags_corrupt_data_checks():
    results = {
        "ohlc_consistency": (["symbol"], [("AAPL",)]),
        "stale_symbols": (["symbol"], [("MSFT",)]),
        "invalid_corporate_actions": (["symbol"], []),
    }
    assert blocking_findings(results) == ["ohlc_consistency"]
    assert blocking_findings({"stale_symbols": (["symbol"], [("MSFT",)])}) == []

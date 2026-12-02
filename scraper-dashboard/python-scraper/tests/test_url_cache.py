from unittest.mock import MagicMock, patch

from scraper.storage.mysql_store import get_blocked_url_hashes, upsert_url_status


def _connection_with_cursor():
    connection = MagicMock()
    cursor = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    return connection, cursor


def test_blocked_hashes_include_processed_dead_and_active_quarantine():
    connection, cursor = _connection_with_cursor()
    cursor.fetchall.return_value = [("processed-hash",), ("dead-hash",), ("quarantine-hash",)]

    with (
        patch("scraper.storage.mysql_store.get_db_connection", return_value=connection),
        patch("scraper.storage.mysql_store._ensure_schema"),
    ):
        blocked = get_blocked_url_hashes()

    assert blocked == {"processed-hash", "dead-hash", "quarantine-hash"}
    assert "retry_after > UTC_TIMESTAMP()" in cursor.execute.call_args.args[0]
    connection.close.assert_called_once()


def test_url_cache_upsert_uses_backoff_and_makes_404_permanent():
    connection, cursor = _connection_with_cursor()

    with (
        patch("scraper.storage.mysql_store.get_db_connection", return_value=connection),
        patch("scraper.storage.mysql_store._ensure_schema"),
    ):
        upsert_url_status("https://jobs.example.test/closed", "quarantine", 404)

    query, params = cursor.execute.call_args.args
    assert "INTERVAL 24 HOUR" in query
    assert "INTERVAL 7 DAY" in query
    assert "INTERVAL 30 DAY" in query
    assert params[3] == "dead"
    assert params[4] == 404

"""main.py continua funcionando sem as tabelas da Fase 3 e respeita fontes desligadas."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pymysql

import main
from scraper.pipeline import SourceResult
from scraper.sources.ats_discovery import AtsDiscoveryAdapter
from scraper.storage import mysql_store


def test_without_phase3_tables_no_source_is_disabled():
    cursor = MagicMock()
    cursor.execute.side_effect = pymysql.err.ProgrammingError(
        1146, "Table 'x.scraper_sources' doesn't exist"
    )
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor

    with patch.object(mysql_store, "get_db_connection", return_value=connection):
        assert mysql_store.get_disabled_source_slugs() == set()


def test_without_database_no_source_is_disabled():
    with patch.object(
        mysql_store, "get_db_connection", side_effect=pymysql.err.OperationalError(2003, "x")
    ):
        assert mysql_store.get_disabled_source_slugs() == set()


def run_main(disabled, verify_code=0):
    adapters = [
        SimpleNamespace(source_slug="adzuna"),
        SimpleNamespace(source_slug="remotive"),
        AtsDiscoveryAdapter(),
    ]
    processed = []

    def process(adapter, filters, now):
        processed.append(adapter.source_slug)
        return SourceResult()

    with (
        patch.object(main, "build_adapters", return_value=adapters),
        patch.object(main, "get_disabled_source_slugs", return_value=disabled),
        patch.object(main, "load_url_filters"),
        patch.object(main, "process_source", side_effect=process),
        patch.object(main, "persist_jobs", return_value={"added": 0, "unchanged": 0}),
        patch.object(main, "persist_jobs_to_mysql"),
        patch.object(main, "verify_jobs", return_value=verify_code),
    ):
        return main.main(), processed


def test_main_runs_every_source_when_none_is_disabled():
    code, processed = run_main(set())

    assert code == 0 and processed == ["adzuna", "remotive", "ats_discovery"]


def test_main_skips_sources_disabled_in_the_panel():
    _, processed = run_main({"remotive", "ats_discovery"})

    assert processed == ["adzuna"]


def test_main_still_exits_with_error_when_the_brake_trips():
    code, _ = run_main(set(), verify_code=1)

    assert code == 1

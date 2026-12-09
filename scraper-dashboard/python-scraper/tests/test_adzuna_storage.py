"""Gravação e limpeza no MySQL, com cursor falso (sem banco)."""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from scraper.models.job import NormalizedJob
from scraper.storage.mysql_store import (
    REQUIRED_COLUMNS,
    _check_stored_row,
    cleanup_dead_jobs,
    persist_jobs_to_mysql,
)


def make_job(job_id, title="Enfermeiro", description="Descrição A"):
    return NormalizedJob(
        source="adzuna",
        source_url=f"https://www.adzuna.com.br/details/{job_id}",
        external_id=job_id,
        title=title,
        company="Acme",
        description=description,
        category="Saúde",
        city="Recife",
        state="Pernambuco",
        fetched_at=datetime.now(timezone.utc),
    )


def fake_connection(rows=(), has_category=True):
    cursor = MagicMock()
    cursor.fetchall.return_value = list(rows)
    cursor.fetchone.return_value = ("category",) if has_category else None
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    return connection, cursor


def persist(jobs, **options):
    connection, cursor = fake_connection(**options)
    with (
        patch("scraper.storage.mysql_store.get_db_connection", return_value=connection),
        patch("scraper.storage.mysql_store._ensure_schema"),
    ):
        persist_jobs_to_mysql(jobs)
    if not cursor.executemany.call_args_list:
        return "", []
    return cursor.executemany.call_args_list[0].args


def test_category_column_is_not_created_automatically():
    assert "category" not in REQUIRED_COLUMNS


def test_saves_area_when_column_exists():
    sql, records = persist([make_job("1")])

    assert "content_hash, category" in sql
    assert "category = VALUES(category)" in sql
    assert records[0][-1] == "Saúde"
    assert sql.count("%s") == len(records[0])


def test_saves_without_area_before_the_migration():
    sql, records = persist([make_job("1")], has_category=False)

    assert "category" not in sql
    assert sql.count("%s") == len(records[0]) == 15


def test_skips_repeated_job_in_the_batch_and_in_the_database():
    stored = [("ENFERMEIRO", "Acme", "Recife", "Pernambuco", "hash-antigo")]
    jobs = [
        make_job("1"),  # já está no banco com outra descrição
        make_job("2", title="Vendedor"),
        make_job("3", title="Vendedor", description="Descrição B"),
    ]

    _, records = persist(jobs, rows=stored)

    assert [record[3] for record in records] == ["2"]


def test_identical_stored_job_is_still_updated():
    job = make_job("1")
    job.content_hash = "mesmo-hash"

    _, records = persist([job], rows=[("Enfermeiro", "Acme", "Recife", "Pernambuco", "mesmo-hash")])

    assert len(records) == 1


def test_cleanup_never_opens_adzuna_links():
    row = (1, "Enfermeiro", "adzuna", "https://www.adzuna.com.br/details/1", None, "x")
    with patch(
        "scraper.storage.mysql_store.check_url_alive",
        side_effect=AssertionError("abriu link"),
    ):
        assert _check_stored_row(row) == (1, "Enfermeiro", "", None)


def test_cleanup_removes_adzuna_jobs_only_by_age():
    row = (1, "Enfermeiro", "adzuna", "https://www.adzuna.com.br/details/1", None, "x")
    connection, cursor = fake_connection(rows=[row])
    with (
        patch("scraper.storage.mysql_store.get_db_connection", return_value=connection),
        patch("scraper.storage.mysql_store._ensure_schema"),
    ):
        cleanup_dead_jobs(max_workers=1)

    deletes = [c.args for c in cursor.execute.call_args_list if c.args[0].startswith("DELETE")]
    assert len(deletes) == 1
    sql, params = deletes[0]
    assert "source = 'adzuna'" in sql
    assert "COALESCE(published_at, fetched_at)" in sql
    assert params == (45,)

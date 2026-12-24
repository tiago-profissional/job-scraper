"""MySQL temporário local (XAMPP) para os testes do painel.

Cria um banco `tmp_painel_<id>` em 127.0.0.1, aplica as migrations e o apaga no
fim. Nunca lê o .env: a conexão é montada aqui. Sem MySQL local, os testes que
usam o fixture são pulados.
"""
import uuid
from pathlib import Path

import pymysql
import pytest

from scraper.storage import mysql_store

LOCAL_HOST = "127.0.0.1"
PREFIX = "tmp_painel_"
MIGRATIONS = Path(__file__).parents[1] / "migrations"
STRICT = "SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ZERO_DATE,NO_ZERO_IN_DATE'"


def _connect(database=None):
    connection = pymysql.connect(
        host=LOCAL_HOST, port=3306, user="root", password="", database=database,
        autocommit=True, connect_timeout=3, charset="utf8mb4",
        init_command=STRICT if database else None,
    )
    assert connection.host == LOCAL_HOST  # só grava ou apaga em 127.0.0.1
    return connection


def _apply_sql_file(cursor, name):
    text = "\n".join(
        line for line in (MIGRATIONS / name).read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    )
    for statement in filter(None, (s.strip() for s in text.split(";"))):
        cursor.execute(statement)


@pytest.fixture(scope="module")
def temp_database():
    try:
        admin = _connect()
    except pymysql.MySQLError:
        pytest.skip("MySQL local (127.0.0.1) indisponível")

    name = PREFIX + uuid.uuid4().hex[:10]
    with admin.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(mysql_store, "get_db_connection", lambda: _connect(name))
        monkeypatch.setenv("DB_HOST", LOCAL_HOST)
        monkeypatch.setenv("DB_PORT", "3306")
        monkeypatch.setenv("DB_NAME", name)
        monkeypatch.setenv("DB_PASSWORD", "senha-que-nao-pode-aparecer")
        setup = _connect(name)
        with setup.cursor() as cursor:
            mysql_store._ensure_schema(cursor)
            _apply_sql_file(cursor, "001_add_jobs_category.sql")
            _apply_sql_file(cursor, "002_fase3_painel.sql")
            _apply_sql_file(cursor, "003_fase4_render.sql")
            _apply_sql_file(cursor, "004_fase2_retry_qualidade.sql")
            _apply_sql_file(cursor, "005_novas_fontes.sql")
        setup.close()
        yield name
    finally:
        monkeypatch.undo()
        assert name.startswith(PREFIX)
        with admin.cursor() as cursor:
            cursor.execute(f"DROP DATABASE `{name}`")
        admin.close()


@pytest.fixture
def db(temp_database):
    """Banco temporário zerado (as 20 fontes ligadas)."""
    connection = _connect(temp_database)
    with connection.cursor() as cursor:
        for table in (
            "scraper_runs", "quarantine_jobs", "scraper_url_cache",
            "blocked_signatures", "jobs", "render_requests",
        ):
            cursor.execute(f"DELETE FROM {table}")
        cursor.execute("UPDATE scraper_sources SET enabled = 1")
    yield connection
    connection.close()

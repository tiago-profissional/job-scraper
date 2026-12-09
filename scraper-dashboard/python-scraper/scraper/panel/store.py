"""Consultas do painel ao MySQL (fontes, fila de execuções e quarentena)."""
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urlsplit

import pymysql

from scraper.fetching.http_client import hash_url
from scraper.storage import mysql_store

ACTIVE_STATUSES = ("queued", "running")
STAGING_STATUSES = ("pending", "analyzed")
RUN_STATUSES = ("queued", "running", "succeeded", "failed")
WORKER_LOCK_PREFIX = "scraper_panel_worker"
STALE_RUN_ERROR = "Interrompida: o worker anterior parou antes de terminar."

RUN_COLUMNS = (
    "id, kind, source, target_id, status, requested_at, started_at, finished_at, "
    "found, valid, invalid, saved, error, retry_of"
)


class PanelError(Exception):
    pass


class NotFound(PanelError):
    pass


class Conflict(PanelError):
    pass


def _iso(value, *, utc: bool = True):
    if not isinstance(value, datetime):
        return value
    return value.isoformat() + ("Z" if utc else "")


@contextmanager
def _session():
    connection = mysql_store.get_db_connection()
    try:
        with connection.cursor() as cursor:
            yield connection, cursor
    finally:
        connection.close()


@contextmanager
def _transaction():
    with _session() as (connection, cursor):
        connection.begin()
        try:
            yield cursor
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


def _run_dict(row) -> dict:
    keys = [name.strip() for name in RUN_COLUMNS.split(",")]
    data = dict(zip(keys, row))
    for key in ("requested_at", "started_at", "finished_at"):
        data[key] = _iso(data[key])
    return data


def _optional(cursor, sql, params=None):
    """Resultado da consulta, ou None se a tabela de outra fase ainda não existe."""
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    except pymysql.err.ProgrammingError as err:
        if err.args and err.args[0] == 1146:
            return None
        raise


# ---------- fontes ----------

def list_sources() -> list[dict]:
    with _session() as (_, cursor):
        cursor.execute("SELECT slug, name, enabled FROM scraper_sources ORDER BY slug")
        sources = {
            slug: {"id": slug, "name": name, "enabled": bool(enabled),
                   "active_run": None, "last_run": None}
            for slug, name, enabled in cursor.fetchall()
        }
        # Só há uma execução ativa por fonte, e ela é sempre a mais recente
        cursor.execute(
            f"SELECT {', '.join('r.' + c.strip() for c in RUN_COLUMNS.split(','))} "
            "FROM scraper_runs r JOIN ("
            "SELECT MAX(id) AS id FROM scraper_runs WHERE kind = 'source' GROUP BY source"
            ") latest ON r.id = latest.id"
        )
        for row in cursor.fetchall():
            run = _run_dict(row)
            source = sources.get(run["source"])
            if source is None:
                continue
            source["last_run"] = {
                key: run[key]
                for key in ("id", "status", "finished_at", "found", "valid", "saved", "error")
            }
            if run["status"] in ACTIVE_STATUSES:
                source["active_run"] = run["id"]
        return list(sources.values())


def set_source_enabled(slug: str, enabled: bool) -> dict:
    with _session() as (_, cursor):
        cursor.execute("SELECT 1 FROM scraper_sources WHERE slug = %s", (slug,))
        if cursor.fetchone() is None:
            raise NotFound("Fonte não encontrada.")
        cursor.execute(
            "UPDATE scraper_sources SET enabled = %s WHERE slug = %s", (int(enabled), slug)
        )
    return next(source for source in list_sources() if source["id"] == slug)


def is_source_enabled(slug: str) -> bool | None:
    with _session() as (_, cursor):
        cursor.execute("SELECT enabled FROM scraper_sources WHERE slug = %s", (slug,))
        row = cursor.fetchone()
    return None if row is None else bool(row[0])


# ---------- fila ----------

def enqueue_source_run(slug: str, *, retry_of: int | None = None) -> int:
    """Grava o pedido. 409 se a fonte está desligada, na fila ou rodando."""
    with _transaction() as cursor:
        # A linha da fonte serializa pedidos simultâneos para a mesma fonte
        cursor.execute("SELECT enabled FROM scraper_sources WHERE slug = %s FOR UPDATE", (slug,))
        row = cursor.fetchone()
        if row is None:
            raise NotFound("Fonte não encontrada.")
        if not row[0]:
            raise Conflict("A fonte está desligada.")
        cursor.execute(
            "SELECT COUNT(*) FROM scraper_runs WHERE kind = 'source' AND source = %s "
            "AND status IN ('queued', 'running')",
            (slug,),
        )
        if cursor.fetchone()[0]:
            raise Conflict("A fonte já está na fila ou rodando.")
        cursor.execute(
            "INSERT INTO scraper_runs (kind, source, status, requested_at, retry_of) "
            "VALUES ('source', %s, 'queued', UTC_TIMESTAMP(), %s)",
            (slug, retry_of),
        )
        return cursor.lastrowid


def _lock_staging_item(cursor, item_id: int) -> tuple:
    cursor.execute(
        "SELECT status, url FROM quarantine_jobs WHERE id = %s FOR UPDATE", (item_id,)
    )
    row = cursor.fetchone()
    if row is None:
        raise NotFound("Item da quarentena não encontrado.")
    if row[0] not in STAGING_STATUSES:
        raise Conflict(f"O item já foi resolvido ({row[0]}).")
    cursor.execute(
        "SELECT COUNT(*) FROM scraper_runs WHERE kind = 'approve' AND target_id = %s "
        "AND status IN ('queued', 'running')",
        (item_id,),
    )
    if cursor.fetchone()[0]:
        raise Conflict("O item já tem uma aprovação na fila ou rodando.")
    return row


def enqueue_approve_run(item_id: int, *, retry_of: int | None = None) -> int:
    with _transaction() as cursor:
        _lock_staging_item(cursor, item_id)
        cursor.execute(
            "INSERT INTO scraper_runs (kind, target_id, status, requested_at, retry_of) "
            "VALUES ('approve', %s, 'queued', UTC_TIMESTAMP(), %s)",
            (item_id, retry_of),
        )
        return cursor.lastrowid


def reject_item(item_id: int) -> None:
    """Rejeita: o item sai da quarentena e a URL não volta mais (cache 'dead')."""
    with _transaction() as cursor:
        _, url = _lock_staging_item(cursor, item_id)
        cursor.execute(
            "UPDATE quarantine_jobs SET status = 'rejected' WHERE id = %s", (item_id,)
        )
        cursor.execute(
            """
            INSERT INTO scraper_url_cache (
                url_hash, url, domain, status, http_code, fail_count, retry_after, updated_at
            ) VALUES (%s, %s, %s, 'dead', NULL, 1, NULL, UTC_TIMESTAMP())
            ON DUPLICATE KEY UPDATE
                status = 'dead', retry_after = NULL, updated_at = UTC_TIMESTAMP()
            """,
            (hash_url(url), url, urlsplit(url).hostname),
        )


def retry_run(run_id: int) -> int:
    run = get_run(run_id)
    if run["status"] != "failed":
        raise Conflict("Só execuções com falha podem ser repetidas.")
    if run["kind"] == "approve":
        return enqueue_approve_run(run["target_id"], retry_of=run_id)
    return enqueue_source_run(run["source"], retry_of=run_id)


# ---------- consultas ----------

def list_runs(*, limit: int, offset: int, status: str | None, source: str | None) -> list[dict]:
    clauses, params = [], []
    if status:
        clauses.append("status = %s")
        params.append(status)
    if source:
        clauses.append("source = %s")
        params.append(source)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _session() as (_, cursor):
        cursor.execute(
            f"SELECT {RUN_COLUMNS} FROM scraper_runs {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            (*params, limit, offset),
        )
        return [_run_dict(row) for row in cursor.fetchall()]


def get_run(run_id: int) -> dict:
    with _session() as (_, cursor):
        cursor.execute(f"SELECT {RUN_COLUMNS} FROM scraper_runs WHERE id = %s", (run_id,))
        row = cursor.fetchone()
    if row is None:
        raise NotFound("Execução não encontrada.")
    return _run_dict(row)


def list_staging(*, limit: int, offset: int) -> list[dict]:
    with _session() as (_, cursor):
        cursor.execute(
            """
            SELECT id, source, url, domain, quarantine_reason, LEFT(clean_text, 500),
                   status, created_at
            FROM quarantine_jobs
            WHERE status IN ('pending', 'analyzed')
            ORDER BY created_at, id
            LIMIT %s OFFSET %s
            """,
            (limit, offset),
        )
        items = [
            {
                "id": row[0], "source": row[1], "url": row[2], "domain": row[3],
                "reason": row[4], "preview": row[5] or "", "status": row[6],
                "created_at": _iso(row[7], utc=False),
                "approval": {"state": "none", "run_id": None, "last_error": None,
                             "last_attempt_at": None},
            }
            for row in cursor.fetchall()
        ]
        if items:
            marks = ", ".join(["%s"] * len(items))
            cursor.execute(
                "SELECT id, target_id, status, error, finished_at, requested_at "
                f"FROM scraper_runs WHERE kind = 'approve' AND target_id IN ({marks}) "
                "ORDER BY id",
                [item["id"] for item in items],
            )
            by_id = {item["id"]: item for item in items}
            for run_id, target, status, error, finished, requested in cursor.fetchall():
                by_id[target]["approval"] = {
                    "state": "none" if status == "succeeded" else status,
                    "run_id": run_id,
                    "last_error": error if status == "failed" else None,
                    "last_attempt_at": _iso(finished or requested),
                }
        return items


def metrics_summary() -> dict:
    with _session() as (_, cursor):
        cursor.execute("SELECT COUNT(*), COALESCE(SUM(enabled), 0) FROM scraper_sources")
        total, enabled = cursor.fetchone()
        cursor.execute("SELECT status, COUNT(*) FROM scraper_runs GROUP BY status")
        runs_total = {status: count for status, count in cursor.fetchall()}
        cursor.execute(
            "SELECT status, COUNT(*) FROM scraper_runs "
            "WHERE finished_at >= DATE_SUB(UTC_TIMESTAMP(), INTERVAL 24 HOUR) GROUP BY status"
        )
        runs_24h = {status: count for status, count in cursor.fetchall()}

        def grouped(sql):
            rows = _optional(cursor, sql)
            return None if rows is None else {key: count for key, count in rows}

        jobs_by_source = grouped("SELECT source, COUNT(*) FROM jobs GROUP BY source")
        return {
            "sources": {"total": total, "enabled": int(enabled)},
            "runs": {
                "queued": runs_total.get("queued", 0),
                "running": runs_total.get("running", 0),
                "succeeded_24h": runs_24h.get("succeeded", 0),
                "failed_24h": runs_24h.get("failed", 0),
            },
            "quarantine": grouped("SELECT status, COUNT(*) FROM quarantine_jobs GROUP BY status"),
            "url_cache": grouped("SELECT status, COUNT(*) FROM scraper_url_cache GROUP BY status"),
            "jobs": None if jobs_by_source is None else {
                "total": sum(jobs_by_source.values()), "by_source": jobs_by_source,
            },
        }


def database_is_up() -> bool:
    try:
        with _session() as (_, cursor):
            cursor.execute("SELECT 1")
        return True
    except pymysql.MySQLError:
        return False


# ---------- worker ----------

def _lock_name() -> str:
    return f"{WORKER_LOCK_PREFIX}:{mysql_store.database_target()[2]}"[:64]


def acquire_worker_lock():
    """Conexão que segura a trava do worker, ou None se outro worker já a tem.

    A trava vale enquanto a conexão viver: se o worker morrer, o MySQL a solta.
    """
    connection = mysql_store.get_db_connection()
    with connection.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s, 0)", (_lock_name(),))
        if cursor.fetchone()[0] == 1:
            return connection
    connection.close()
    return None


def lock_is_held(connection) -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT IS_USED_LOCK(%s) = CONNECTION_ID()", (_lock_name(),))
            return cursor.fetchone()[0] == 1
    except pymysql.MySQLError:
        return False


def recover_stale_runs() -> int:
    """Só é seguro com a trava: execuções 'running' são de um worker que morreu."""
    with _session() as (_, cursor):
        cursor.execute(
            "UPDATE scraper_runs SET status = 'failed', finished_at = UTC_TIMESTAMP(), "
            "error = %s WHERE status = 'running'",
            (STALE_RUN_ERROR,),
        )
        return cursor.rowcount


def claim_next_run() -> dict | None:
    with _session() as (_, cursor):
        cursor.execute("SELECT id FROM scraper_runs WHERE status = 'queued' ORDER BY id LIMIT 1")
        row = cursor.fetchone()
        if row is None:
            return None
        cursor.execute(
            "UPDATE scraper_runs SET status = 'running', started_at = UTC_TIMESTAMP() "
            "WHERE id = %s AND status = 'queued'",
            (row[0],),
        )
        if cursor.rowcount != 1:
            return None
        cursor.execute(f"SELECT {RUN_COLUMNS} FROM scraper_runs WHERE id = %s", (row[0],))
        return _run_dict(cursor.fetchone())


def finish_run(run_id: int, *, error: str | None = None, found: int = 0, valid: int = 0,
               invalid: int = 0, saved: int = 0) -> None:
    with _session() as (_, cursor):
        cursor.execute(
            "UPDATE scraper_runs SET status = %s, finished_at = UTC_TIMESTAMP(), "
            "found = %s, valid = %s, invalid = %s, saved = %s, error = %s WHERE id = %s",
            ("failed" if error else "succeeded", found, valid, invalid, saved, error, run_id),
        )


def get_quarantine_item(item_id: int) -> dict | None:
    with _session() as (_, cursor):
        cursor.execute(
            "SELECT id, source, url, domain, status FROM quarantine_jobs WHERE id = %s",
            (item_id,),
        )
        row = cursor.fetchone()
    if row is None:
        return None
    return {"id": row[0], "source": row[1], "url": row[2], "domain": row[3], "status": row[4]}


def mark_quarantine_approved(item_id: int) -> None:
    with _session() as (_, cursor):
        cursor.execute(
            "UPDATE quarantine_jobs SET status = 'approved' "
            "WHERE id = %s AND status IN ('pending', 'analyzed')",
            (item_id,),
        )

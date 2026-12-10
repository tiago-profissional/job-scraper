"""Fila `render_requests` (migration 003) e trava de um único worker por banco."""
from contextlib import contextmanager
import time

import pymysql

from scraper.fetching.http_client import hash_url
from scraper.storage import mysql_store

LOCK_PREFIX = "scraper_render_worker"
CACHE_MINUTES = 10          # um resultado "done" recente é reaproveitado
KEEP_HOURS = 24             # linhas mais antigas são apagadas pelo worker
MAX_HTML_CHARS = 900_000    # abaixo do max_allowed_packet padrão do MySQL
STALE_REASON = "Interrompida: o worker de renderização parou antes de terminar."
FINAL_STATUSES = ("done", "blocked", "failed", "timeout")


@contextmanager
def _session():
    connection = mysql_store.get_db_connection()
    try:
        with connection.cursor() as cursor:
            yield connection, cursor
    finally:
        connection.close()


def _lock_name() -> str:
    return f"{LOCK_PREFIX}:{mysql_store.database_target()[2]}"[:64]


def acquire_worker_lock():
    """Conexão que segura a trava, ou None se já existe outro worker de renderização."""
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


def worker_is_running() -> bool:
    """Há um worker de renderização vivo neste banco? (evita esperar por ninguém)"""
    with _session() as (_, cursor):
        cursor.execute("SELECT IS_USED_LOCK(%s)", (_lock_name(),))
        return cursor.fetchone()[0] is not None


def enqueue(url: str) -> int:
    """Pedido novo, ou o id de um pedido igual já na fila / concluído há pouco."""
    url_hash = hash_url(url)
    with _session() as (_, cursor):
        cursor.execute(
            "SELECT id FROM render_requests WHERE url_hash = %s AND (status IN ('queued', 'running') "
            "OR (status = 'done' AND finished_at > UTC_TIMESTAMP() - INTERVAL %s MINUTE)) "
            "ORDER BY id DESC LIMIT 1",
            (url_hash, CACHE_MINUTES),
        )
        row = cursor.fetchone()
        if row:
            return row[0]
        cursor.execute(
            "INSERT INTO render_requests (url, url_hash, status, requested_at) "
            "VALUES (%s, %s, 'queued', UTC_TIMESTAMP())",
            (url, url_hash),
        )
        return cursor.lastrowid


def get_request(request_id: int) -> dict | None:
    with _session() as (_, cursor):
        cursor.execute(
            "SELECT id, url, status, http_status, reason, html FROM render_requests WHERE id = %s",
            (request_id,),
        )
        row = cursor.fetchone()
    if row is None:
        return None
    keys = ("id", "url", "status", "http_status", "reason", "html")
    return dict(zip(keys, row))


def wait_for_result(request_id: int, timeout_s: float, *, poll_s: float = 1.0,
                    sleep=time.sleep, clock=time.monotonic) -> dict | None:
    """Resultado final do pedido, ou None se não terminou dentro do prazo."""
    deadline = clock() + timeout_s
    while True:
        request = get_request(request_id)
        if request is None:
            return None
        if request["status"] in FINAL_STATUSES:
            return request
        if clock() >= deadline:
            return None
        sleep(poll_s)


def claim_next() -> dict | None:
    """Pega o pedido mais antigo da fila (só o worker com a trava chama isto)."""
    connection = mysql_store.get_db_connection()
    try:
        with connection.cursor() as cursor:
            connection.begin()
            try:
                cursor.execute(
                    "SELECT id, url FROM render_requests WHERE status = 'queued' "
                    "ORDER BY id LIMIT 1 FOR UPDATE"
                )
                row = cursor.fetchone()
                if row is None:
                    connection.commit()
                    return None
                cursor.execute(
                    "UPDATE render_requests SET status = 'running', started_at = UTC_TIMESTAMP() "
                    "WHERE id = %s",
                    (row[0],),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return {"id": row[0], "url": row[1]}
    finally:
        connection.close()


def finish(request_id: int, status: str, *, html: str | None = None,
           http_status: int | None = None, reason: str | None = None) -> None:
    if status not in FINAL_STATUSES:
        raise ValueError(f"status final inválido: {status}")
    if html is not None and len(html) > MAX_HTML_CHARS:
        html = html[:MAX_HTML_CHARS]
    with _session() as (_, cursor):
        cursor.execute(
            "UPDATE render_requests SET status = %s, finished_at = UTC_TIMESTAMP(), "
            "http_status = %s, reason = %s, html = %s WHERE id = %s",
            (status, http_status, (reason or None) and reason[:255], html, request_id),
        )


def recover_stale() -> int:
    """Só é seguro com a trava: pedidos 'running' são de um worker que morreu."""
    with _session() as (_, cursor):
        cursor.execute(
            "UPDATE render_requests SET status = 'failed', finished_at = UTC_TIMESTAMP(), "
            "reason = %s WHERE status = 'running'",
            (STALE_REASON,),
        )
        return cursor.rowcount


def purge_old() -> int:
    with _session() as (_, cursor):
        cursor.execute(
            "DELETE FROM render_requests WHERE status IN ('done', 'blocked', 'failed', 'timeout') "
            "AND finished_at < UTC_TIMESTAMP() - INTERVAL %s HOUR",
            (KEEP_HOURS,),
        )
        return cursor.rowcount

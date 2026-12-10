"""Fila render_requests e trava do worker, num MySQL temporário local (ver conftest.py)."""
import pytest

from scraper.render import store

URL = "https://jobs.ashbyhq.com/acme/1234"


def sql(db, query, params=None):
    with db.cursor() as cursor:
        cursor.execute(query, params)
        return cursor.fetchall()


def status_of(db, request_id):
    return sql(db, "SELECT status FROM render_requests WHERE id = %s", (request_id,))[0][0]


def test_enqueue_reuses_a_request_already_waiting(db):
    first = store.enqueue(URL)
    assert store.enqueue(URL) == first
    assert store.enqueue(URL + "?x=1") != first
    assert sql(db, "SELECT COUNT(*) FROM render_requests")[0][0] == 2


def test_recent_done_result_is_reused_but_an_old_one_is_not(db):
    request_id = store.enqueue(URL)
    store.finish(request_id, "done", html="<p>pronto</p>", http_status=200)
    assert store.enqueue(URL) == request_id

    sql(db, "UPDATE render_requests SET finished_at = UTC_TIMESTAMP() - INTERVAL 11 MINUTE")
    assert store.enqueue(URL) != request_id


def test_failed_and_blocked_results_are_never_reused(db):
    for status in ("failed", "blocked", "timeout"):
        request_id = store.enqueue(URL)
        store.finish(request_id, status, reason="motivo")
        assert store.enqueue(URL) != request_id
        sql(db, "DELETE FROM render_requests")


def test_claim_is_fifo_and_marks_running(db):
    first, second = store.enqueue(URL), store.enqueue(URL + "?b=2")

    claimed = store.claim_next()
    assert claimed == {"id": first, "url": URL}
    assert status_of(db, first) == "running" and status_of(db, second) == "queued"
    assert store.claim_next()["id"] == second
    assert store.claim_next() is None


def test_finish_stores_the_result_and_truncates_huge_html(db):
    request_id = store.enqueue(URL)
    store.claim_next()
    store.finish(request_id, "done", html="x" * (store.MAX_HTML_CHARS + 500), http_status=200)

    row = store.get_request(request_id)
    assert row["status"] == "done" and row["http_status"] == 200
    assert len(row["html"]) == store.MAX_HTML_CHARS
    assert sql(db, "SELECT finished_at FROM render_requests")[0][0] is not None


def test_finish_rejects_non_final_status(db):
    with pytest.raises(ValueError):
        store.finish(store.enqueue(URL), "running")


def test_wait_for_result_returns_the_final_row_or_none_on_deadline(db):
    request_id = store.enqueue(URL)
    ticks = iter(range(100))
    assert store.wait_for_result(request_id, 3, sleep=lambda s: None, clock=lambda: next(ticks)) is None

    store.finish(request_id, "blocked", reason="CAPTCHA")
    result = store.wait_for_result(request_id, 3, sleep=lambda s: None)
    assert result["status"] == "blocked" and result["reason"] == "CAPTCHA"
    assert store.wait_for_result(999999, 1, sleep=lambda s: None) is None


def test_recover_stale_fails_running_requests_only(db):
    running, queued = store.enqueue(URL), store.enqueue(URL + "?b=2")
    store.claim_next()

    assert store.recover_stale() == 1
    assert status_of(db, running) == "failed" and status_of(db, queued) == "queued"


def test_purge_old_keeps_recent_and_unfinished(db):
    old, recent, waiting = store.enqueue(URL), store.enqueue(URL + "?b=2"), store.enqueue(URL + "?c=3")
    store.finish(old, "done", html="a")
    store.finish(recent, "done", html="b")
    sql(db, "UPDATE render_requests SET finished_at = UTC_TIMESTAMP() - INTERVAL 25 HOUR WHERE id = %s", (old,))

    assert store.purge_old() == 1
    assert [r[0] for r in sql(db, "SELECT id FROM render_requests ORDER BY id")] == [recent, waiting]


def test_only_one_worker_lock_per_database(db):
    assert store.worker_is_running() is False
    first = store.acquire_worker_lock()
    assert first is not None and store.lock_is_held(first)
    assert store.worker_is_running() is True
    assert store.acquire_worker_lock() is None  # um segundo worker não entra

    first.close()
    assert store.worker_is_running() is False
    again = store.acquire_worker_lock()
    assert again is not None
    again.close()


def test_render_and_panel_workers_use_different_locks(db):
    from scraper.panel import store as panel_store

    panel_lock = panel_store.acquire_worker_lock()
    render_lock = store.acquire_worker_lock()
    try:
        assert panel_lock is not None and render_lock is not None
    finally:
        for lock in (panel_lock, render_lock):
            if lock:
                lock.close()

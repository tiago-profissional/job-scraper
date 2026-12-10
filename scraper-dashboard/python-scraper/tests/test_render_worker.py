"""Worker de renderização: limites de páginas simultâneas, de tempo e de total."""
import asyncio

import pytest

from scraper.render import store, worker
from scraper.render.browser import RenderResult

BASE = "https://jobs.ashbyhq.com/acme/"
GOOD_HTML = "<html><body>" + "Descrição completa da vaga. " * 30 + "</body></html>"


def sql(db, query, params=None):
    with db.cursor() as cursor:
        cursor.execute(query, params)
        return cursor.fetchall()


def serve(render_fn, **options):
    options = {"max_concurrent": 2, "page_timeout": 5, "max_pages": 50, "once": True,
               "poll_seconds": 0.01, **options}
    return asyncio.run(worker.serve(render_fn=render_fn, **options))


def statuses(db):
    return [row[0] for row in sql(db, "SELECT status FROM render_requests ORDER BY id")]


async def instant_ok(url, timeout_s):
    return RenderResult("done", html=GOOD_HTML, http_status=200)


def test_worker_renders_the_queue_and_stores_results(db):
    ids = [store.enqueue(f"{BASE}{n}") for n in range(3)]

    assert serve(instant_ok) == 0

    assert statuses(db) == ["done"] * 3
    row = store.get_request(ids[0])
    assert row["html"] == GOOD_HTML and row["http_status"] == 200


def test_never_more_pages_at_once_than_the_limit(db):
    for n in range(7):
        store.enqueue(f"{BASE}{n}")
    current = peak = 0

    async def slow(url, timeout_s):
        nonlocal current, peak
        current += 1
        peak = max(peak, current)
        await asyncio.sleep(0.15)
        current -= 1
        return RenderResult("done", html=GOOD_HTML, http_status=200)

    assert serve(slow, max_concurrent=2) == 0
    assert peak == 2  # usa o paralelismo, mas nunca passa do limite
    assert statuses(db) == ["done"] * 7

    sql(db, "DELETE FROM render_requests")
    for n in range(4):
        store.enqueue(f"{BASE}{n}")
    peak = 0
    assert serve(slow, max_concurrent=1) == 0
    assert peak == 1


def test_page_timeout_is_passed_to_the_renderer(db):
    store.enqueue(BASE + "1")
    received = []

    async def spy(url, timeout_s):
        received.append(timeout_s)
        return RenderResult("done", html=GOOD_HTML)

    serve(spy, page_timeout=7)
    assert received == [7]


def test_renderer_that_hangs_is_cut_off_as_timeout(db, monkeypatch):
    monkeypatch.setattr(worker, "HARD_MARGIN_S", 0.2)
    request_id = store.enqueue(BASE + "1")
    store.enqueue(BASE + "2")

    async def hang_first(url, timeout_s):
        if url.endswith("/1"):
            await asyncio.sleep(30)
        return RenderResult("done", html=GOOD_HTML)

    assert serve(hang_first, page_timeout=0.1) == 0
    assert store.get_request(request_id)["status"] == "timeout"
    assert statuses(db) == ["timeout", "done"]  # o travamento não derruba a fila


def test_page_limit_per_run_leaves_the_rest_queued(db):
    for n in range(5):
        store.enqueue(f"{BASE}{n}")

    # simultâneas > limite de páginas: só o teto de páginas segura a terceira
    assert serve(instant_ok, max_pages=2, max_concurrent=4) == 0
    assert statuses(db) == ["done", "done", "queued", "queued", "queued"]


def test_urls_outside_the_allowed_domains_are_never_rendered(db):
    evil = [
        "https://evil.example/vaga",
        "http://jobs.ashbyhq.com/acme/1",
        "https://jobs.lever.co/acme/1",
        "https://ashbyhq.com.evil.example/x",
    ]
    for url in evil:
        sql(db, "INSERT INTO render_requests (url, url_hash, status, requested_at) "
                "VALUES (%s, 'h', 'queued', UTC_TIMESTAMP())", (url,))
    called = []

    async def spy(url, timeout_s):
        called.append(url)
        return RenderResult("done", html=GOOD_HTML)

    serve(spy)
    assert called == []
    assert statuses(db) == ["failed"] * 4
    assert "fora dos domínios" in sql(db, "SELECT reason FROM render_requests")[0][0]


def test_renderer_crash_fails_only_that_request(db):
    first = store.enqueue(BASE + "1")
    store.enqueue(BASE + "2")

    async def flaky(url, timeout_s):
        if url.endswith("/1"):
            raise RuntimeError("falha interna")
        return RenderResult("done", html=GOOD_HTML)

    assert serve(flaky) == 0
    assert statuses(db) == ["failed", "done"]
    assert "RuntimeError" in store.get_request(first)["reason"]


def test_blocked_result_is_recorded_as_blocked(db):
    request_id = store.enqueue(BASE + "1")

    async def blocked(url, timeout_s):
        return RenderResult("blocked", http_status=403, reason="HTTP 403: acesso negado")

    serve(blocked)
    row = store.get_request(request_id)
    assert (row["status"], row["http_status"], row["html"]) == ("blocked", 403, None)


def test_second_worker_does_not_start_and_leaves_the_queue_alone(db):
    request_id = store.enqueue(BASE + "1")
    held = store.acquire_worker_lock()
    try:
        assert serve(instant_ok) == 2
    finally:
        held.close()
    assert store.get_request(request_id)["status"] == "queued"


def test_worker_recovers_requests_left_running_by_a_dead_worker(db):
    request_id = store.enqueue(BASE + "1")
    store.claim_next()  # fica "running" sem ninguém processando

    serve(instant_ok)
    row = store.get_request(request_id)
    assert row["status"] == "failed" and "parou" in row["reason"]


def test_main_clamps_cli_limits(monkeypatch):
    seen = {}

    async def fake_run(**options):
        seen.update(options)
        return 0

    monkeypatch.setattr(worker, "_run_with_browser", fake_run)
    assert worker.main(["--once", "--max-concurrent", "50", "--page-timeout", "999", "--max-pages", "99999"]) == 0
    assert seen["max_concurrent"] == 4 and seen["page_timeout"] == 60 and seen["max_pages"] == 500
    assert seen["once"] is True

"""Reserva de renderização na descoberta de ATS e na aprovação da quarentena."""
import threading
import time
from unittest.mock import patch

import httpx
import pymysql
import pytest

from scraper.panel.approval import approve_quarantine_item
from scraper.render import fallback, store
from scraper.sources.ats_discovery import AtsDiscoveryAdapter
from test_panel_worker import FakeGemini, add_item, good_job, sql

ASHBY = "https://jobs.ashbyhq.com/acme/1234"
LEVER = "https://jobs.lever.co/acme/1234"
SHELL = "<html><body><p>You need to enable JavaScript to run this app.</p></body></html>"
RENDERED = "<html><body><main>" + "Engenheiro de software: requisitos e responsabilidades. " * 20 + "</main></body></html>"


class Renderer:
    def __init__(self, result=RENDERED, error=None):
        self.result, self.error, self.calls = result, error, []

    def __call__(self, url):
        self.calls.append(url)
        if self.error:
            raise self.error
        return self.result


# ---------- render_if_needed ----------

def test_renders_only_when_httpx_was_not_enough():
    renderer = Renderer()
    assert fallback.render_if_needed(ASHBY, SHELL, renderer=renderer) == (RENDERED, True)
    assert renderer.calls == [ASHBY]


def test_page_that_httpx_already_got_is_not_rendered():
    renderer = Renderer()
    assert fallback.render_if_needed(ASHBY, RENDERED, renderer=renderer) == (RENDERED, False)
    assert renderer.calls == []


def test_other_ats_hosts_never_use_the_browser():
    renderer = Renderer()
    assert fallback.render_if_needed(LEVER, SHELL, renderer=renderer) == (SHELL, False)
    assert renderer.calls == []


@pytest.mark.parametrize("renderer", [
    Renderer(result=None),                                   # worker bloqueado / sem resposta
    Renderer(result="<html><body>curto</body></html>"),      # renderizou, mas não melhorou
    Renderer(error=pymysql.err.OperationalError(2003, "sem banco")),
    Renderer(error=pymysql.err.ProgrammingError(1146, "tabela não existe")),
])
def test_any_failure_keeps_the_httpx_page(renderer):
    assert fallback.render_if_needed(ASHBY, SHELL, renderer=renderer) == (SHELL, False)


# ---------- fila de verdade: render_via_queue ----------

def test_no_worker_running_means_no_waiting_and_no_request(db):
    started = time.monotonic()
    assert fallback.render_via_queue(ASHBY) is None
    assert time.monotonic() - started < 2
    assert sql(db, "SELECT COUNT(*) FROM render_requests")[0][0] == 0


def test_request_is_answered_by_a_running_worker(db):
    lock = store.acquire_worker_lock()

    def fake_worker():
        for _ in range(100):
            request = store.claim_next()
            if request:
                store.finish(request["id"], "done", html=RENDERED, http_status=200)
                return
            time.sleep(0.05)

    thread = threading.Thread(target=fake_worker)
    thread.start()
    try:
        assert fallback.render_via_queue(ASHBY) == RENDERED
    finally:
        thread.join()
        lock.close()


@pytest.mark.parametrize("status", ["blocked", "failed", "timeout"])
def test_blocked_or_failed_render_returns_nothing(db, status):
    lock = store.acquire_worker_lock()

    def fake_worker():
        for _ in range(100):
            request = store.claim_next()
            if request:
                store.finish(request["id"], status, reason="CAPTCHA")
                return
            time.sleep(0.05)

    thread = threading.Thread(target=fake_worker)
    thread.start()
    try:
        assert fallback.render_via_queue(ASHBY) is None
    finally:
        thread.join()
        lock.close()


def test_worker_that_never_answers_ends_by_deadline(db, monkeypatch):
    monkeypatch.setenv("RENDER_WAIT_S", "1")
    lock = store.acquire_worker_lock()
    try:
        started = time.monotonic()
        assert fallback.render_via_queue(ASHBY) is None
        assert time.monotonic() - started < 5
    finally:
        lock.close()


def test_missing_table_does_not_break_the_flow(db):
    sql(db, "DROP TABLE render_requests")
    try:
        assert fallback.render_if_needed(ASHBY, SHELL) == (SHELL, False)
    finally:
        from conftest import _apply_sql_file
        with db.cursor() as cursor:
            _apply_sql_file(cursor, "003_fase4_render.sql")


# ---------- descoberta de ATS ----------

def discovery_fetch(url, html, renderer):
    adapter = AtsDiscoveryAdapter()
    adapter.renderer = renderer
    with patch("scraper.sources.ats_discovery.fetch_html", return_value=(url, html)):
        return adapter, adapter.fetch({"url": url})


def test_discovery_uses_the_rendered_page_and_counts_it():
    renderer = Renderer()
    adapter, item = discovery_fetch(ASHBY, SHELL, renderer)

    assert item == {"url": ASHBY, "html": RENDERED}
    assert adapter.metrics["rendered_via_browser"] == 1


def test_discovery_does_not_render_lever_or_complete_pages():
    for url, html in ((LEVER, SHELL), (ASHBY, RENDERED)):
        renderer = Renderer()
        adapter, item = discovery_fetch(url, html, renderer)
        assert item["html"] == html
        assert renderer.calls == [] and adapter.metrics["rendered_via_browser"] == 0


def test_discovery_keeps_going_when_rendering_is_blocked():
    adapter, item = discovery_fetch(ASHBY, SHELL, Renderer(result=None))
    assert item["html"] == SHELL and adapter.metrics["rendered_via_browser"] == 0


# ---------- aprovação manual da quarentena ----------

class RecordingGemini(FakeGemini):
    def generate_content(self, **kwargs):
        self.prompts = getattr(self, "prompts", []) + [kwargs["contents"]]
        return super().generate_content(**kwargs)


def approve_ashby(db, tmp_path, renderer):
    item_id = add_item(db, url=ASHBY, source="ats_discovery")
    gemini = RecordingGemini(job=good_job())
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=SHELL))
    result = approve_quarantine_item(
        {"id": item_id, "url": ASHBY},
        client=httpx.Client(transport=transport, follow_redirects=False),
        gemini_client=gemini, renderer=renderer,
        raw_path=tmp_path / "raw.json", processed_path=tmp_path / "processed.json",
    )
    return result, gemini


def test_approval_sends_the_rendered_text_to_gemini(db, tmp_path):
    renderer = Renderer()
    result, gemini = approve_ashby(db, tmp_path, renderer)

    assert result["saved"] == 1
    assert renderer.calls == [ASHBY]
    assert "Engenheiro de software" in gemini.prompts[0]
    assert "enable JavaScript" not in gemini.prompts[0]


def test_approval_without_renderer_help_still_uses_the_httpx_page(db, tmp_path):
    _, gemini = approve_ashby(db, tmp_path, Renderer(result=None))

    assert "enable JavaScript" in gemini.prompts[0]

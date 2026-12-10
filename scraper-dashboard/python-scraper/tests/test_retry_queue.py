"""Fase 2: retry automático (5 min, 30 min, 2 h), só para erro transitório (migration 004)."""
import httpx
import pytest
from fastapi.testclient import TestClient

from scraper import pipeline
from scraper.errors import TransientSourceError
from scraper.panel import store, worker
from scraper.panel.app import create_app
from scraper.storage import mysql_store
from test_idempotent_collection import FakeAdapter, make_items
from test_panel_worker import (
    AUTH, TOKEN, FakeGemini, add_item, approve, good_job, page_client, sql,
)


@pytest.fixture
def client(db):
    return TestClient(create_app(TOKEN), base_url="http://127.0.0.1", headers=AUTH)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Sem API real e sem checar links na internet."""
    monkeypatch.setattr(pipeline, "validate_job", lambda *a, **k: [])
    monkeypatch.setattr("scraper.sources.ats_discovery.get_api_key", lambda name: None)
    mysql_store.clear_schema_cache()


class FlakyAdapter(FakeAdapter):
    """Falha na rede nos itens `failing` (ou na descoberta inteira)."""

    def __init__(self, items, *, failing=(), discover_error=None, error=None):
        super().__init__(items)
        self.failing, self.discover_error = set(failing), discover_error
        self.error = error or httpx.ConnectError("sem rede")

    def discover(self):
        if self.discover_error:
            raise self.discover_error
        return super().discover()

    def fetch(self, item):
        if item["id"] in self.failing:
            raise self.error
        return item


def use_adapter(monkeypatch, adapter):
    monkeypatch.setattr(pipeline, "build_adapters", lambda: [adapter])


def runs(db):
    return sql(
        db,
        "SELECT id, status, retry_of, retry_count, transient, "
        "TIMESTAMPDIFF(MINUTE, UTC_TIMESTAMP(), run_after), error "
        "FROM scraper_runs ORDER BY id",
    )


def work_once(tmp_path):
    return worker.run_worker(
        once=True, raw_path=tmp_path / "raw.json", processed_path=tmp_path / "processed.json"
    )


def make_due(db):
    sql(db, "UPDATE scraper_runs SET run_after = UTC_TIMESTAMP() - INTERVAL 1 MINUTE "
            "WHERE status = 'queued'")


def enqueue(client, slug="remotive"):
    response = client.post(f"/sources/{slug}/run")
    assert response.status_code == 202
    return response.json()["run_id"]


def test_network_failure_schedules_a_retry_in_5_minutes(client, db, tmp_path, monkeypatch):
    use_adapter(monkeypatch, FlakyAdapter(make_items(3), failing={2}))
    first = enqueue(client)

    assert work_once(tmp_path) == 0

    original, retry = runs(db)
    assert original[0] == first and original[1] == "failed" and original[4] == 1
    assert "Falha transitória" in original[6] and "Nova tentativa 1/3 em 5 min" in original[6]
    assert retry[1] == "queued" and retry[2] == first and retry[3] == 1
    assert 3 <= retry[5] <= 5  # run_after ≈ agora + 5 min
    # o que foi coletado antes da falha ficou gravado
    assert sql(db, "SELECT COUNT(*) FROM jobs")[0][0] == 2


def test_the_retry_does_not_start_before_its_time(client, db, tmp_path, monkeypatch):
    use_adapter(monkeypatch, FlakyAdapter(make_items(2), discover_error=TransientSourceError("429")))
    enqueue(client)
    work_once(tmp_path)
    assert len(runs(db)) == 2

    work_once(tmp_path)  # ainda faltam ~5 min: nada roda

    assert [r[1] for r in runs(db)] == ["failed", "queued"]
    assert store.claim_next_run() is None
    make_due(db)
    assert store.claim_next_run()["id"] == runs(db)[1][0]


def test_delays_are_5_minutes_30_minutes_then_2_hours_and_stop_after_three(
    client, db, tmp_path, monkeypatch
):
    use_adapter(monkeypatch, FlakyAdapter(make_items(2), discover_error=TransientSourceError("503")))
    enqueue(client)
    delays = []
    for _ in range(4):
        work_once(tmp_path)
        make_due(db)
        queued = [r for r in runs(db) if r[1] == "queued"]
        if queued:
            delays.append(sql(db, "SELECT retry_count FROM scraper_runs WHERE id = %s", (queued[0][0],))[0][0])
        work_once(tmp_path)  # a nova tentativa também falha
        make_due(db)

    rows = runs(db)
    assert [r[1] for r in rows] == ["failed"] * 4  # original + 3 tentativas
    assert [r[3] for r in rows] == [0, 1, 2, 3]
    assert "Nova tentativa 1/3 em 5 min" in rows[0][6]
    assert "Nova tentativa 2/3 em 30 min" in rows[1][6]
    assert "Nova tentativa 3/3 em 120 min" in rows[2][6]
    assert "Nova tentativa" not in rows[3][6]  # limite atingido: sem quinta execução
    assert store.claim_next_run() is None


def test_delay_constants():
    assert store.RETRY_DELAYS_MINUTES == (5, 30, 120) and store.MAX_RETRIES == 3


@pytest.mark.parametrize("error", [
    httpx.HTTPStatusError("x", request=httpx.Request("GET", "https://a.b"),
                          response=httpx.Response(404)),
    ValueError("dado inválido"),
])
def test_permanent_errors_are_not_retried(client, db, tmp_path, monkeypatch, error):
    adapter = FlakyAdapter(make_items(2), discover_error=error)
    use_adapter(monkeypatch, adapter)
    enqueue(client)

    work_once(tmp_path)

    (only,) = runs(db)
    assert only[1] == "failed" and only[4] == 0 and "Nova tentativa" not in (only[6] or "")


@pytest.mark.parametrize("status,retried", [(429, True), (503, True), (500, True), (401, False), (404, False)])
def test_http_status_decides_whether_to_retry(client, db, tmp_path, monkeypatch, status, retried):
    response = httpx.Response(status, request=httpx.Request("GET", "https://a.b"))
    error = httpx.HTTPStatusError("x", request=response.request, response=response)
    use_adapter(monkeypatch, FlakyAdapter(make_items(2), discover_error=error))
    enqueue(client)

    work_once(tmp_path)

    assert len(runs(db)) == (2 if retried else 1)


def test_a_successful_retry_ends_the_chain(client, db, tmp_path, monkeypatch):
    adapter = FlakyAdapter(make_items(3), failing={3})
    use_adapter(monkeypatch, adapter)
    enqueue(client)
    work_once(tmp_path)
    adapter.failing = set()  # a rede voltou
    make_due(db)

    work_once(tmp_path)

    rows = runs(db)
    assert [r[1] for r in rows] == ["failed", "succeeded"]
    assert sql(db, "SELECT COUNT(*) FROM jobs")[0][0] == 3  # sem duplicar os 2 já gravados


def test_disabled_source_gets_no_retry(client, db, tmp_path, monkeypatch):
    use_adapter(monkeypatch, FlakyAdapter(make_items(2), discover_error=TransientSourceError("x")))
    enqueue(client)
    sql(db, "UPDATE scraper_sources SET enabled = 0 WHERE slug = 'remotive'")

    work_once(tmp_path)

    assert len(runs(db)) == 1


def test_manual_run_replaces_the_scheduled_retry(client, db, tmp_path, monkeypatch):
    use_adapter(monkeypatch, FlakyAdapter(make_items(2), discover_error=TransientSourceError("x")))
    enqueue(client)
    work_once(tmp_path)
    scheduled = runs(db)[1][0]

    manual = enqueue(client)  # sem 409: substitui a tentativa agendada

    rows = {r[0]: r for r in runs(db)}
    assert rows[scheduled][1] == "failed" and "Substituída" in rows[scheduled][6]
    assert rows[manual][1] == "queued" and rows[manual][3] == 0


def test_transient_approval_failure_is_retried_but_permanent_is_not(client, db, tmp_path):
    transient_item = add_item(db)
    approve(client, transient_item)
    worker.run_worker(
        once=True, raw_path=tmp_path / "r.json", processed_path=tmp_path / "p.json",
        client=page_client(lambda r: httpx.Response(503))[0], gemini_client=FakeGemini(job=good_job()),
    )
    assert [r[1] for r in runs(db)] == ["failed", "queued"]

    sql(db, "DELETE FROM scraper_runs")
    permanent_item = add_item(db, url="https://jobs.lever.co/acme/456")
    approve(client, permanent_item)
    worker.run_worker(
        once=True, raw_path=tmp_path / "r.json", processed_path=tmp_path / "p.json",
        client=page_client(lambda r: httpx.Response(404))[0], gemini_client=FakeGemini(job=good_job()),
    )
    assert [r[1] for r in runs(db)] == ["failed"]


def test_without_migration_004_everything_still_works_without_retry(client, db, tmp_path, monkeypatch):
    monkeypatch.setattr(mysql_store, "has_column", lambda table, column: False)
    use_adapter(monkeypatch, FlakyAdapter(make_items(2), discover_error=TransientSourceError("x")))
    enqueue(client)

    work_once(tmp_path)

    (only,) = runs_without_retry_columns(db)
    assert only[1] == "failed"
    assert client.get("/runs").json()[0]["status"] == "failed"
    assert "retry_count" not in client.get("/runs").json()[0]


def runs_without_retry_columns(db):
    return sql(db, "SELECT id, status FROM scraper_runs ORDER BY id")


def test_api_exposes_retry_information(client, db, tmp_path, monkeypatch):
    use_adapter(monkeypatch, FlakyAdapter(make_items(2), discover_error=TransientSourceError("x")))
    enqueue(client)
    work_once(tmp_path)

    original, retry = reversed(client.get("/runs").json())

    assert original["transient"] is True and original["retry_count"] == 0
    assert retry["retry_count"] == 1 and retry["retry_of"] == original["id"] and retry["run_after"]


def test_schedule_retry_refuses_after_three_attempts_and_for_disabled_sources(client, db):
    run = {"id": 1, "kind": "source", "source": "remotive", "target_id": None, "retry_count": 3}
    assert store.schedule_retry(run) is None  # limite

    sql(db, "UPDATE scraper_sources SET enabled = 0 WHERE slug = 'remotive'")
    assert store.schedule_retry({**run, "retry_count": 0}) is None  # fonte desligada
    assert runs(db) == ()

    sql(db, "UPDATE scraper_sources SET enabled = 1 WHERE slug = 'remotive'")
    assert store.schedule_retry({**run, "retry_count": 0})["minutes"] == 5
    assert store.schedule_retry({**run, "retry_count": 1, "id": 2}) is None  # já há uma na fila

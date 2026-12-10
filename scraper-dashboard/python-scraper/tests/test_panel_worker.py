"""Worker do painel contra um MySQL temporário local (ver conftest.py)."""
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from scraper import pipeline
from scraper.enrichment.llm_extractor import ExtractedJob
from scraper.panel import store, worker
from scraper.panel.app import create_app
from scraper.sources.adzuna import AdzunaAdapter
from scraper.sources.remotive import RemotiveAdapter

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ITEM_URL = "https://jobs.lever.co/acme/123"
PAGE = (Path(__file__).parent / "fixtures" / "inhire_job.html").read_text(encoding="utf-8")
DESCRIPTION = (
    "Desenvolva APIs Python, participe de revisoes de codigo e colabore com o time "
    "de produto. A vaga oferece trabalho remoto no Brasil."
)


@pytest.fixture
def client(db):
    return TestClient(create_app(TOKEN), base_url="http://127.0.0.1", headers=AUTH)


def sql(db, query, params=None):
    with db.cursor() as cursor:
        cursor.execute(query, params)
        return cursor.fetchall()


def add_item(db, url=ITEM_URL, status="pending", source="lever"):
    sql(
        db,
        "INSERT INTO quarantine_jobs (source, url, domain, quarantine_reason, clean_text, status) "
        "VALUES (%s, %s, %s, 'soft_404_no_job_signals', 'texto', %s)",
        (source, url, url.split("/")[2], status),
    )
    return sql(db, "SELECT LAST_INSERT_ID()")[0][0]


def work(tmp_path, **options):
    return worker.run_worker(
        once=True, raw_path=tmp_path / "raw.json", processed_path=tmp_path / "processed.json",
        **options,
    )


def last_run(client):
    return client.get("/runs").json()[0]


def item_status(db, item):
    return sql(db, "SELECT status FROM quarantine_jobs WHERE id = %s", (item,))[0][0]


def cache_status(db, url=ITEM_URL):
    rows = sql(db, "SELECT status FROM scraper_url_cache WHERE url = %s", (url,))
    return rows[0][0] if rows else None


class FakeGemini:
    """Cliente falso do Gemini: devolve a vaga pronta ou levanta o erro dado."""

    def __init__(self, job=None, error=None):
        self.models = self
        self.job, self.error, self.calls = job, error, 0

    def generate_content(self, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(parsed=self.job, text=None)


def good_job(**changes):
    values = dict(
        title="Desenvolvedor Python", company="Empresa Exemplo", description=DESCRIPTION,
        location="Remoto - Brasil", work_mode="remote", is_valid_job=True,
    )
    return ExtractedJob(**{**values, **changes})


def page_client(handler=None):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        return handler(request) if handler else httpx.Response(200, text=PAGE)

    transport = httpx.MockTransport(respond)
    return httpx.Client(transport=transport, follow_redirects=False), calls


def approve(client, item):
    response = client.post(f"/jobs/{item}/approve")
    assert response.status_code == 202
    return response.json()["run_id"]


# ---------- ajuste 1: aprovação que falha não marca "dead" ----------

FAILURES = {
    "gemini_refuses": (
        lambda: FakeGemini(job=good_job(is_valid_job=False, rejection_reason="vaga encerrada")),
        None, "recusou a página: vaga encerrada",
    ),
    "gemini_fails": (
        lambda: FakeGemini(error=httpx.TimeoutException("timeout")),
        None, "Falha na extração com o Gemini",
    ),
    "network_error": (
        lambda: FakeGemini(job=good_job()),
        lambda request: (_ for _ in ()).throw(httpx.ConnectError("sem rede")),
        "Erro de rede ao baixar a página (ConnectError)",
    ),
    "http_404": (lambda: FakeGemini(job=good_job()), lambda request: httpx.Response(404), "HTTP 404"),
    "validation": (
        lambda: FakeGemini(job=good_job(description="curta demais")),
        None, "A validação recusou a vaga: description_too_short",
    ),
}


@pytest.mark.parametrize("case", FAILURES)
def test_failed_approval_keeps_the_item_pending_and_never_marks_the_url_dead(
    case, client, db, tmp_path
):
    make_gemini, handler, expected_error = FAILURES[case]
    item = add_item(db)
    run_id = approve(client, item)
    http_client, _ = page_client(handler)

    assert work(tmp_path, client=http_client, gemini_client=make_gemini()) == 0

    run = client.get(f"/runs/{run_id}").json()
    assert run["status"] == "failed" and expected_error in run["error"]
    assert item_status(db, item) == "pending"
    assert cache_status(db) is None  # nada de "dead" no cache
    assert sql(db, "SELECT COUNT(*) FROM jobs")[0][0] == 0
    approval = client.get("/jobs/staging").json()[0]["approval"]
    # Falha transitória (rede, timeout) já tem nova tentativa na fila; a permanente não
    expected_state = "queued" if case in ("gemini_fails", "network_error") else "failed"
    assert approval["state"] == expected_state and expected_error in approval["last_error"]


def test_approval_works_even_if_the_cache_and_signatures_would_block_the_url(client, db, tmp_path):
    item = add_item(db)
    # A URL consta como morta no cache e há uma assinatura aprovada que casa com a página
    sql(db, "INSERT INTO scraper_url_cache (url_hash, url, domain, status, http_code, fail_count) "
            "VALUES (SHA2(%s, 256), %s, 'jobs.lever.co', 'dead', 404, 3)", (ITEM_URL, ITEM_URL))
    sql(db, "INSERT INTO blocked_signatures (domain, pattern_type, pattern_value, confidence, approved) "
            "VALUES ('jobs.lever.co', 'text_phrase', 'menu de navegação', 0.99, 1), "
            "('jobs.lever.co', 'url_path', '/acme/', 0.99, 1)")
    gemini = FakeGemini(job=good_job())
    approve(client, item)

    work(tmp_path, client=page_client()[0], gemini_client=gemini)

    assert gemini.calls == 1
    assert last_run(client)["status"] == "succeeded"
    assert item_status(db, item) == "approved"
    assert sql(db, "SELECT title, source FROM jobs") == (("Desenvolvedor Python", "ats_discovery"),)
    assert cache_status(db) == "processed"  # a vaga publicada substitui o "dead"
    assert json.loads((tmp_path / "processed.json").read_text(encoding="utf-8"))[0]["title"] == (
        "Desenvolvedor Python"
    )
    assert client.get("/jobs/staging").json() == []


def test_approval_does_not_consult_the_url_cache_or_signatures(client, db, tmp_path, monkeypatch):
    from scraper.fetching import http_client
    from scraper.panel import approval
    from scraper.storage import mysql_store

    def forbidden(*args, **kwargs):
        raise AssertionError("a aprovação manual não pode consultar o cache nem as assinaturas")

    for module, name in (
        (mysql_store, "get_blocked_url_hashes"),
        (mysql_store, "get_approved_signatures"),
        (http_client, "check_url_alive"),
        (http_client, "fetch_html"),
        (approval, "validate_job"),
    ):
        if name == "validate_job":
            original = approval.validate_job

            def checked(job, **kwargs):
                assert kwargs.get("skip_link_check") is True and "blocked_hashes" not in kwargs
                return original(job, **kwargs)

            monkeypatch.setattr(approval, name, checked)
        else:
            monkeypatch.setattr(module, name, forbidden)
    item = add_item(db)
    approve(client, item)

    work(tmp_path, client=page_client()[0], gemini_client=FakeGemini(job=good_job()))

    assert last_run(client)["status"] == "succeeded"


def test_failed_approval_can_be_retried_and_then_succeeds(client, db, tmp_path):
    item = add_item(db)
    failed_run = approve(client, item)
    work(tmp_path, client=page_client(lambda r: httpx.Response(503))[0],
         gemini_client=FakeGemini(job=good_job()))
    assert client.get(f"/runs/{failed_run}").json()["status"] == "failed"

    assert client.post(f"/runs/{failed_run}/retry").status_code == 202
    work(tmp_path, client=page_client()[0], gemini_client=FakeGemini(job=good_job()))

    assert last_run(client)["status"] == "succeeded"
    assert item_status(db, item) == "approved"


def test_approval_that_would_duplicate_a_job_keeps_the_item_pending(client, db, tmp_path):
    item = add_item(db)
    approve(client, item)
    work(tmp_path, client=page_client()[0], gemini_client=FakeGemini(job=good_job()))
    other = add_item(db, url="https://jobs.lever.co/acme/999")
    approve(client, other)

    work(tmp_path, client=page_client()[0],
         gemini_client=FakeGemini(job=good_job(description=DESCRIPTION + " Outra versão do texto.")))

    run = last_run(client)
    assert run["status"] == "failed" and "mesmo título, empresa e cidade" in run["error"]
    assert item_status(db, other) == "pending"
    assert cache_status(db, "https://jobs.lever.co/acme/999") is None


# ---------- ajuste 2: só HTTPS dos domínios permitidos ----------

@pytest.mark.parametrize(
    "url",
    ["http://jobs.lever.co/acme/1", "https://evil.example/vaga", "https://jobs.lever.co.evil.example/1"],
)
def test_worker_never_downloads_urls_outside_the_allowed_domains(url, client, db, tmp_path):
    item = add_item(db, url=url)
    approve(client, item)
    http_client, calls = page_client()
    gemini = FakeGemini(job=good_job())

    work(tmp_path, client=http_client, gemini_client=gemini)

    assert calls == [] and gemini.calls == 0
    assert last_run(client)["status"] == "failed"
    assert "domínio permitido" in last_run(client)["error"]
    assert item_status(db, item) == "pending"


def test_worker_does_not_follow_a_redirect_to_a_disallowed_host(client, db, tmp_path):
    item = add_item(db)
    approve(client, item)
    http_client, calls = page_client(
        lambda request: httpx.Response(302, headers={"location": "https://evil.example/x"})
    )
    gemini = FakeGemini(job=good_job())

    work(tmp_path, client=http_client, gemini_client=gemini)

    assert calls == [ITEM_URL] and gemini.calls == 0
    assert "redirecionou para fora" in last_run(client)["error"]
    assert item_status(db, item) == "pending" and cache_status(db) is None


# ---------- ajuste 3: um worker por vez ----------

def test_second_worker_does_not_touch_the_runs_of_the_first(client, db, tmp_path, capsys):
    sql(db, "INSERT INTO scraper_runs (kind, source, status, requested_at, started_at) "
            "VALUES ('source', 'adzuna', 'running', UTC_TIMESTAMP(), UTC_TIMESTAMP())")
    sql(db, "INSERT INTO scraper_runs (kind, source, status, requested_at) "
            "VALUES ('source', 'lever', 'queued', UTC_TIMESTAMP())")
    first_worker = store.acquire_worker_lock()
    assert first_worker is not None
    try:
        assert store.acquire_worker_lock() is None
        assert work(tmp_path) == 1  # o segundo worker desiste
    finally:
        first_worker.close()

    assert "Já existe um worker" in capsys.readouterr().out
    statuses = {r["source"]: r["status"] for r in client.get("/runs").json()}
    assert statuses == {"adzuna": "running", "lever": "queued"}  # intactas


def test_new_worker_recovers_runs_left_running_by_a_dead_worker(client, db, tmp_path, monkeypatch):
    sql(db, "INSERT INTO scraper_runs (kind, source, status, requested_at, started_at) "
            "VALUES ('source', 'adzuna', 'running', UTC_TIMESTAMP(), UTC_TIMESTAMP())")
    monkeypatch.setattr(pipeline, "build_adapters", lambda: [])

    assert work(tmp_path) == 0

    run = last_run(client)
    assert run["status"] == "failed" and run["error"] == store.STALE_RUN_ERROR
    assert client.post("/sources/adzuna/run").status_code == 202  # a fonte volta a aceitar pedidos


def test_lock_is_released_when_the_worker_ends(db, tmp_path):
    assert work(tmp_path) == 0

    lock = store.acquire_worker_lock()
    assert lock is not None and store.lock_is_held(lock)
    lock.close()


def test_worker_prints_host_and_database_but_not_the_password(db, tmp_path, capsys):
    work(tmp_path)

    output = capsys.readouterr().out
    assert "127.0.0.1:3306/tmp_painel_" in output
    assert "senha-que-nao-pode-aparecer" not in output


# ---------- execução de fontes ----------

def adzuna_item(number):
    return {
        "id": str(number),
        "redirect_url": f"https://www.adzuna.com.br/details/{number}",
        "title": f"Enfermeiro especialista {number}",
        "company": {"display_name": f"Hospital {number}"},
        "description": "Atendimento de pacientes, plantões e rotinas do hospital. " * 3,
        "location": {
            "display_name": "Recife, Pernambuco",
            "area": ["Brasil", "Nordeste", "Pernambuco", "Recife"],
        },
        "created": datetime.now(timezone.utc).isoformat(),
    }


def fake_sources(adzuna_discover, remotive_discover=lambda: []):
    class FakeAdzuna(AdzunaAdapter):
        def discover(self, *args, **kwargs):
            return adzuna_discover()

    class FakeRemotive(RemotiveAdapter):
        def discover(self, *args, **kwargs):
            return remotive_discover()

    return lambda: [FakeAdzuna(), FakeRemotive()]


def test_source_run_records_counts_and_saves_jobs(client, db, tmp_path, monkeypatch):
    items = [adzuna_item(n) for n in range(1, 4)] + [{**adzuna_item(9), "company": {"display_name": ""}}]
    monkeypatch.setattr(pipeline, "build_adapters", fake_sources(lambda: items))
    run_id = client.post("/sources/adzuna/run").json()["run_id"]

    work(tmp_path)

    run = client.get(f"/runs/{run_id}").json()
    assert (run["status"], run["found"], run["valid"], run["invalid"], run["saved"]) == (
        "succeeded", 4, 3, 1, 3,
    )
    assert run["started_at"] and run["finished_at"] and run["error"] is None
    assert sql(db, "SELECT COUNT(*) FROM jobs WHERE source = 'adzuna'")[0][0] == 3
    assert len(json.loads((tmp_path / "processed.json").read_text(encoding="utf-8"))) == 3
    assert client.get("/sources").json()[0]["last_run"]["status"] == "succeeded"


def test_failed_source_run_hides_secrets_and_does_not_stop_the_queue(
    client, db, tmp_path, monkeypatch
):
    monkeypatch.setenv("FAKE_API_KEY", "valor-secreto-123")

    def explode():
        raise RuntimeError("GET https://api.exemplo/x?app_key=abc999 falhou: valor-secreto-123")

    monkeypatch.setattr(pipeline, "build_adapters", fake_sources(explode))
    failing = client.post("/sources/adzuna/run").json()["run_id"]
    healthy = client.post("/sources/remotive/run").json()["run_id"]

    work(tmp_path)

    failed = client.get(f"/runs/{failing}").json()
    assert failed["status"] == "failed" and "RuntimeError" in failed["error"]
    for secret in ("abc999", "valor-secreto-123"):
        assert secret not in failed["error"]
    assert client.get(f"/runs/{healthy}").json()["status"] == "succeeded"


def test_source_disabled_after_being_queued_fails_instead_of_running(
    client, db, tmp_path, monkeypatch
):
    monkeypatch.setattr(pipeline, "build_adapters", fake_sources(lambda: [adzuna_item(1)]))
    run_id = client.post("/sources/adzuna/run").json()["run_id"]
    client.patch("/sources/adzuna", json={"enabled": False})

    work(tmp_path)

    run = client.get(f"/runs/{run_id}").json()
    assert run["status"] == "failed" and "desligada" in run["error"]
    assert sql(db, "SELECT COUNT(*) FROM jobs")[0][0] == 0

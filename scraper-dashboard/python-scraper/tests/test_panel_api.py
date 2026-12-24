"""Rotas do painel contra um MySQL temporário local (ver conftest.py)."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from scraper.panel.app import create_app

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(db):
    return TestClient(create_app(TOKEN), base_url="http://127.0.0.1", headers=AUTH)


def sql(db, query, params=None):
    with db.cursor() as cursor:
        cursor.execute(query, params)
        return cursor.fetchall()


def add_run(db, *, status, source="adzuna", kind="source", target_id=None, error=None):
    sql(
        db,
        "INSERT INTO scraper_runs (kind, source, target_id, status, requested_at, error) "
        "VALUES (%s, %s, %s, %s, UTC_TIMESTAMP(), %s)",
        (kind, source, target_id, status, error),
    )
    return sql(db, "SELECT LAST_INSERT_ID()")[0][0]


def add_item(db, url="https://jobs.lever.co/acme/1", status="pending", source="lever"):
    sql(
        db,
        "INSERT INTO quarantine_jobs (source, url, domain, quarantine_reason, clean_text, status) "
        "VALUES (%s, %s, 'jobs.lever.co', 'soft_404_no_job_signals', %s, %s)",
        (source, url, "<b>texto</b> da página " * 40, status),
    )
    return sql(db, "SELECT LAST_INSERT_ID()")[0][0]


# ---------- /health ----------

def test_health_reports_database(client):
    assert client.get("/health").json() == {"status": "ok", "database": "ok"}


# ---------- fontes ----------

def test_lists_every_source(client):
    sources = client.get("/sources").json()

    assert len(sources) == 20
    assert {s["id"] for s in sources} >= {"adzuna", "ats_discovery", "theirstack", "quickin"}
    assert all(s["enabled"] and s["active_run"] is None for s in sources)


def test_toggle_source(client):
    assert client.patch("/sources/lever", json={"enabled": False}).json()["enabled"] is False
    assert client.patch("/sources/lever", json={"enabled": True}).json()["enabled"] is True
    assert client.patch("/sources/nao-existe", json={"enabled": False}).status_code == 404
    assert client.patch("/sources/lever", json={"enabled": "talvez", "x": 1}).status_code == 422


# ---------- POST /sources/{id}/run: 409 ----------

def test_run_returns_202_and_only_queues_the_request(client, db):
    response = client.post("/sources/adzuna/run")

    assert response.status_code == 202
    run_id = response.json()["run_id"]
    row = sql(db, "SELECT kind, source, status, started_at FROM scraper_runs WHERE id = %s", (run_id,))
    assert row == ((("source", "adzuna", "queued", None)),)
    assert client.get(f"/runs/{run_id}").json()["status"] == "queued"


def test_run_returns_404_for_unknown_source(client):
    assert client.post("/sources/nao-existe/run").status_code == 404


@pytest.mark.parametrize("active", ["queued", "running"])
def test_run_returns_409_when_the_source_is_already_active(client, db, active):
    add_run(db, status=active)

    response = client.post("/sources/adzuna/run")

    assert response.status_code == 409
    assert "fila ou rodando" in response.json()["detail"]
    assert sql(db, "SELECT COUNT(*) FROM scraper_runs")[0][0] == 1
    # outra fonte não é afetada
    assert client.post("/sources/remotive/run").status_code == 202


def test_run_returns_409_when_the_source_is_disabled(client, db):
    client.patch("/sources/adzuna", json={"enabled": False})

    response = client.post("/sources/adzuna/run")

    assert response.status_code == 409
    assert "desligada" in response.json()["detail"]
    assert sql(db, "SELECT COUNT(*) FROM scraper_runs")[0][0] == 0


@pytest.mark.parametrize("finished", ["succeeded", "failed"])
def test_run_is_accepted_again_after_the_previous_run_finished(client, db, finished):
    add_run(db, status=finished)

    assert client.post("/sources/adzuna/run").status_code == 202


def test_simultaneous_requests_queue_the_source_only_once(db):
    def post(_):
        other = TestClient(create_app(TOKEN), base_url="http://127.0.0.1", headers=AUTH)
        return other.post("/sources/adzuna/run").status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = sorted(pool.map(post, range(6)))

    assert codes == [202, 409, 409, 409, 409, 409]
    assert sql(db, "SELECT COUNT(*) FROM scraper_runs")[0][0] == 1


def test_a_request_waits_for_the_one_already_checking_the_same_source(db):
    """Determinístico: o primeiro pedido segura a linha da fonte; o segundo espera."""
    import threading
    import time

    from scraper.panel import store

    outcome = {}

    def second_request():
        try:
            outcome["id"] = store.enqueue_source_run("adzuna")
        except store.Conflict as err:
            outcome["conflict"] = str(err)

    first = store.mysql_store.get_db_connection()
    first.begin()
    with first.cursor() as cursor:
        cursor.execute("SELECT enabled FROM scraper_sources WHERE slug = 'adzuna' FOR UPDATE")
        thread = threading.Thread(target=second_request)
        thread.start()
        time.sleep(0.7)  # sem a trava na linha, o segundo já teria gravado aqui
        cursor.execute(
            "INSERT INTO scraper_runs (kind, source, status, requested_at) "
            "VALUES ('source', 'adzuna', 'queued', UTC_TIMESTAMP())"
        )
    first.commit()
    first.close()
    thread.join(timeout=10)

    assert "conflict" in outcome and "id" not in outcome
    assert sql(db, "SELECT COUNT(*) FROM scraper_runs")[0][0] == 1


# ---------- execuções ----------

def test_lists_filters_and_shows_runs(client, db):
    failed = add_run(db, status="failed", error="deu ruim")
    add_run(db, status="succeeded", source="remotive")

    everything = client.get("/runs").json()
    assert [run["id"] for run in everything] == sorted((r["id"] for r in everything), reverse=True)
    assert [r["id"] for r in client.get("/runs", params={"status": "failed"}).json()] == [failed]
    assert len(client.get("/runs", params={"source": "remotive"}).json()) == 1
    detail = client.get(f"/runs/{failed}").json()
    assert detail["error"] == "deu ruim" and detail["requested_at"].endswith("Z")
    assert client.get("/runs/999999").status_code == 404
    assert client.get("/runs", params={"status": "qualquer"}).status_code == 422
    assert client.get("/runs", params={"limit": 0}).status_code == 422


def test_retry_only_failed_runs_and_respects_the_same_conflicts(client, db):
    failed = add_run(db, status="failed", error="x")
    succeeded = add_run(db, status="succeeded", source="remotive")

    assert client.post(f"/runs/{succeeded}/retry").status_code == 409
    assert client.post("/runs/999999/retry").status_code == 404

    response = client.post(f"/runs/{failed}/retry")
    assert response.status_code == 202
    assert client.get(f"/runs/{response.json()['run_id']}").json()["retry_of"] == failed
    # a fonte agora está na fila: repetir de novo é 409
    assert client.post(f"/runs/{failed}/retry").status_code == 409


# ---------- quarentena ----------

def test_staging_lists_only_unresolved_items_with_a_short_preview(client, db):
    pending = add_item(db)
    analyzed = add_item(db, url="https://jobs.lever.co/acme/2", status="analyzed")
    add_item(db, url="https://jobs.lever.co/acme/3", status="approved")
    add_item(db, url="https://jobs.lever.co/acme/4", status="rejected")

    items = client.get("/jobs/staging").json()

    assert [item["id"] for item in items] == [pending, analyzed]
    assert len(items[0]["preview"]) <= 500
    assert items[0]["approval"] == {
        "state": "none", "run_id": None, "last_error": None, "last_attempt_at": None,
    }


def test_approve_queues_a_request_and_shows_its_state_and_error(client, db):
    item = add_item(db)

    response = client.post(f"/jobs/{item}/approve")
    assert response.status_code == 202
    run = client.get(f"/runs/{response.json()['run_id']}").json()
    assert (run["kind"], run["target_id"], run["status"]) == ("approve", item, "queued")
    assert client.get("/jobs/staging").json()[0]["approval"]["state"] == "queued"

    sql(db, "UPDATE scraper_runs SET status = 'failed', error = 'o Gemini recusou' WHERE id = %s",
        (run["id"],))
    approval = client.get("/jobs/staging").json()[0]["approval"]
    assert approval["state"] == "failed" and approval["last_error"] == "o Gemini recusou"


def test_approve_conflicts_and_not_found(client, db):
    item = add_item(db)
    resolved = add_item(db, url="https://jobs.lever.co/acme/9", status="approved")

    assert client.post(f"/jobs/{item}/approve").status_code == 202
    assert client.post(f"/jobs/{item}/approve").status_code == 409  # já na fila
    assert client.post(f"/jobs/{resolved}/approve").status_code == 409
    assert client.post("/jobs/999999/approve").status_code == 404


def test_reject_resolves_the_item_and_blocks_the_url(client, db):
    item = add_item(db)

    assert client.post(f"/jobs/{item}/reject").json() == {"id": item, "status": "rejected"}

    assert sql(db, "SELECT status FROM quarantine_jobs WHERE id = %s", (item,))[0][0] == "rejected"
    assert sql(db, "SELECT status FROM scraper_url_cache")[0][0] == "dead"
    assert client.get("/jobs/staging").json() == []
    assert client.post(f"/jobs/{item}/reject").status_code == 409
    assert client.post("/jobs/999999/reject").status_code == 404


def test_reject_is_refused_while_an_approval_is_active(client, db):
    item = add_item(db)
    client.post(f"/jobs/{item}/approve")

    assert client.post(f"/jobs/{item}/reject").status_code == 409
    assert sql(db, "SELECT status FROM quarantine_jobs WHERE id = %s", (item,))[0][0] == "pending"


# ---------- métricas ----------

def test_metrics_summary(client, db):
    add_run(db, status="queued")
    add_item(db)
    client.patch("/sources/lever", json={"enabled": False})

    summary = client.get("/metrics/summary").json()

    assert summary["sources"] == {"total": 20, "enabled": 19}
    assert summary["runs"]["queued"] == 1
    assert summary["quarantine"] == {"pending": 1}
    assert summary["jobs"] == {"total": 0, "by_source": {}}
    assert "senha-que-nao-pode-aparecer" not in client.get("/metrics/summary").text


def test_missing_phase3_tables_give_a_clear_503(client, db):
    sql(db, "RENAME TABLE scraper_sources TO scraper_sources_off")
    try:
        response = client.get("/sources")
    finally:
        sql(db, "RENAME TABLE scraper_sources_off TO scraper_sources")

    assert response.status_code == 503
    assert "migrations/002_fase3_painel.sql" in response.json()["detail"]

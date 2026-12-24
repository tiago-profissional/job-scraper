"""Fase 2: portão de qualidade no pipeline, revisão no painel e reuso da checagem de link."""
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from scraper import pipeline
from scraper.fetching.http_client import hash_url
from scraper.models.job import RawJob
from scraper.panel import worker
from scraper.panel.app import create_app
from scraper.storage import mysql_store
from scraper.storage.mysql_store import get_pending_quarantine_jobs, persist_jobs_to_mysql
from test_dedup_levels import make_job
from test_idempotent_collection import FakeAdapter, make_items
from test_panel_worker import AUTH, TOKEN, sql

PROFILES = {
    # 10+15+25+14+10+5+5+5 = 89
    "good": dict(location="Brasil", work_mode="remote", apply_url="https://remotive.com/apply",
                 published_at="2026-12-01T00:00:00Z", company="Acme", description="x" * 400),
    # sem empresa e data (o apply_url vem da própria vaga): 10+0+25+14+10+5+0+5 = 69
    "review": dict(location="Brasil", work_mode="remote", company="", description="x" * 400),
    # 5+0+0+0+10+0+0+0 = 15
    "reject": dict(title="Dev", company="", description="curta", location=None),
}


class ProfileAdapter(FakeAdapter):
    def parse(self, item):
        values = dict(
            source=self.source_slug, source_url=item["url"], external_id=str(item["id"]),
            title=f"Desenvolvedor Python {item['id']}", company="Acme", description="x" * 400,
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )
        values.update(PROFILES[item["profile"]])
        return RawJob(**values)


def items(*profiles):
    return [{"id": n, "url": f"https://remotive.com/jobs/{n}", "profile": profile}
            for n, profile in enumerate(profiles, start=1)]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(pipeline, "validate_job", lambda *a, **k: [])
    mysql_store.clear_schema_cache()


@pytest.fixture
def client(db):
    return TestClient(create_app(TOKEN), base_url="http://127.0.0.1", headers=AUTH)


def collect(tmp_path, *profiles, filters=None):
    return pipeline.process_source(
        ProfileAdapter(items(*profiles)), filters or pipeline.UrlFilters(),
        datetime.now(timezone.utc), raw_path=tmp_path / "raw.json",
    )


def review_rows(db):
    return sql(db, "SELECT url, quarantine_reason, quality_score, status, job_json "
                   "FROM quarantine_jobs ORDER BY id")


def test_bands_publish_review_and_reject(db, tmp_path):
    result = collect(tmp_path, "good", "review", "reject")

    assert [job.external_id for job in result.valid_jobs] == ["1"]
    assert (result.sent_to_review, result.rejected_quality) == (1, 1)
    (row,) = review_rows(db)
    assert row[0] == "https://remotive.com/jobs/2" and row[1] == "quality_review"
    assert row[2] == 69 and row[3] == "pending"
    assert json.loads(row[4])["external_id"] == "2"


def test_review_item_is_not_duplicated_on_the_next_run(db, tmp_path):
    collect(tmp_path, "review")
    collect(tmp_path, "review")

    assert len(review_rows(db)) == 1


def test_signature_learner_never_sees_quality_review_items(db, tmp_path):
    collect(tmp_path, "review")
    sql(db, "INSERT INTO quarantine_jobs (source, url, domain, quarantine_reason, clean_text, status) "
            "VALUES ('lever', 'https://jobs.lever.co/a/1', 'jobs.lever.co', 'soft_404_no_job_signals', 'x', 'pending')")

    pending = get_pending_quarantine_jobs()

    assert [item["quarantine_reason"] for item in pending] == ["soft_404_no_job_signals"]


def test_without_migration_004_the_review_band_is_published_but_reject_still_rejects(db, tmp_path, monkeypatch):
    monkeypatch.setattr(mysql_store, "has_column", lambda table, column: False)

    result = collect(tmp_path, "good", "review", "reject")

    assert [job.external_id for job in result.valid_jobs] == ["1", "2"]
    assert (result.sent_to_review, result.rejected_quality) == (0, 1)
    assert review_rows_without_quality(db) == 0


def review_rows_without_quality(db):
    return sql(db, "SELECT COUNT(*) FROM quarantine_jobs")[0][0]


def test_panel_lists_the_score_and_approval_publishes_without_download_or_gemini(client, db, tmp_path):
    collect(tmp_path, "review")
    (staged,) = client.get("/jobs/staging").json()
    assert staged["reason"] == "quality_review" and staged["quality_score"] == 69

    run_id = client.post(f"/jobs/{staged['id']}/approve").json()["run_id"]

    class Boom:
        def __getattr__(self, name):
            raise AssertionError("não pode baixar a página nem chamar o Gemini")

    worker.run_worker(once=True, raw_path=tmp_path / "r.json", processed_path=tmp_path / "p.json",
                      client=Boom(), gemini_client=Boom())

    assert client.get(f"/runs/{run_id}").json()["status"] == "succeeded"
    assert sql(db, "SELECT external_id, title FROM jobs") == (("1", "Desenvolvedor Python 1"),)
    assert sql(db, "SELECT status FROM quarantine_jobs")[0][0] == "approved"
    assert client.get("/jobs/staging").json() == []


def test_rejecting_a_review_item_removes_it_and_blocks_the_url(client, db, tmp_path):
    collect(tmp_path, "review")
    (staged,) = client.get("/jobs/staging").json()

    assert client.post(f"/jobs/{staged['id']}/reject").status_code in (200, 204)

    assert sql(db, "SELECT status FROM scraper_url_cache WHERE url = %s", (staged["url"],))[0][0] == "dead"
    assert pipeline.load_url_filters().blocked_hashes >= {hash_url(staged["url"])}


# ---------- reuso da checagem de link (vagas publicadas não são recusadas na rodada seguinte) ----------

def test_published_url_no_longer_blocks_the_next_run(db):
    persist_jobs_to_mysql([make_job("1", url="https://remotive.example.com/jobs/1")])

    filters = pipeline.load_url_filters()

    url_hash = hash_url("https://remotive.example.com/jobs/1")
    assert url_hash not in filters.blocked_hashes
    assert url_hash in filters.recently_verified
    assert url_hash in mysql_store.get_blocked_url_hashes()  # o cache continua marcando como processada


def test_dead_urls_still_block(db):
    mysql_store.upsert_url_status("https://remotive.example.com/jobs/404", "dead", 404)

    assert hash_url("https://remotive.example.com/jobs/404") in pipeline.load_url_filters().blocked_hashes


def test_recently_verified_link_skips_the_network_check_and_is_not_refreshed(db, tmp_path, monkeypatch):
    persist_jobs_to_mysql([make_job("1", url="https://remotive.com/jobs/1")])
    filters = pipeline.load_url_filters()
    calls = []
    monkeypatch.setattr(pipeline, "validate_job", lambda job, **kw: calls.append(kw["skip_link_check"]) or [])

    result = collect(tmp_path, "good", filters=filters)

    assert calls == [True] and "https://remotive.com/jobs/1" in filters.unverified_urls
    sql(db, "UPDATE scraper_url_cache SET updated_at = UTC_TIMESTAMP() - INTERVAL 10 HOUR")
    persist_jobs_to_mysql(result.valid_jobs, unverified_urls=filters.unverified_urls)
    age = sql(db, "SELECT TIMESTAMPDIFF(HOUR, updated_at, UTC_TIMESTAMP()) FROM scraper_url_cache")[0][0]
    assert age >= 9  # o cache não foi renovado, então a próxima checagem chega no prazo


def test_stale_verification_forces_a_new_link_check(db, tmp_path, monkeypatch):
    persist_jobs_to_mysql([make_job("1", url="https://remotive.com/jobs/1")])
    sql(db, "UPDATE scraper_url_cache SET updated_at = UTC_TIMESTAMP() - INTERVAL 4 DAY")
    filters = pipeline.load_url_filters()
    calls = []
    monkeypatch.setattr(pipeline, "validate_job", lambda job, **kw: calls.append(kw["skip_link_check"]) or [])

    collect(tmp_path, "good", filters=filters)

    assert calls == [False] and not filters.unverified_urls

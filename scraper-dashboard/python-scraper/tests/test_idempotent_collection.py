"""Fase 1: rodar a coleta duas (ou mais) vezes não duplica nada.

Roda o main.py de verdade com adaptadores falsos, num MySQL temporário local
(conftest.py) e com JSONs em pasta temporária. Sem rede e sem chaves reais.
"""
import functools
import json
from datetime import datetime, timezone

import pytest

import main as main_module
from scraper import pipeline
from scraper.models.job import RawJob
from scraper.sources.ats_discovery import AtsDiscoveryAdapter
from scraper.sources.base import JobSourceAdapter

DESCRIPTION = "Desenvolva APIs Python, revise código e colabore com o time de produto. " * 5


class FakeAdapter(JobSourceAdapter):
    source_slug = "remotive"
    id_key = "id"

    def __init__(self, items):
        self.items = items

    def discover(self):
        return [dict(item) for item in self.items]

    def fetch(self, item):
        return item

    def parse(self, item):
        return RawJob(
            source=self.source_slug,
            source_url=item.get("url") or item["link_vaga"],
            external_id=self.source_external_id(item),
            title=item["title"],
            company=item["company"],
            description=item.get("description", DESCRIPTION),
            location="Fortaleza, CE",
            apply_url=item.get("url") or item["link_vaga"],  # vaga completa: passa no score de qualidade
            published_at="2025-12-01T00:00:00Z",
            work_mode="hybrid",
            seniority="junior",
            employment_type="full_time",
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url):
        return url

    def source_external_id(self, raw_job):
        value = raw_job.get(self.id_key)
        return str(value) if value is not None else None


def make_items(count=3, **extra):
    return [
        {"id": n, "url": f"https://remotive.com/jobs/{n}", "title": f"Desenvolvedor Python {n}",
         "company": f"Empresa {n}", **extra}
        for n in range(1, count + 1)
    ]


@pytest.fixture
def collect(db, tmp_path, monkeypatch):
    """Devolve run(adapter) que executa o main.py uma vez e uma função de leitura."""
    raw, processed = tmp_path / "raw.json", tmp_path / "processed.json"
    monkeypatch.setattr(main_module, "PROCESSED_JOBS_PATH", processed)
    monkeypatch.setattr(main_module, "process_source", functools.partial(pipeline.process_source, raw_path=raw))
    monkeypatch.setattr(main_module, "verify_jobs", lambda: 0)
    monkeypatch.setattr(pipeline, "validate_job", lambda *a, **k: [])  # a validação tem testes próprios
    monkeypatch.setattr("scraper.sources.ats_discovery.get_api_key", lambda name: None)  # nada de API real

    def run(*adapters):
        monkeypatch.setattr(main_module, "build_adapters", lambda: [*adapters, AtsDiscoveryAdapter()])
        assert main_module.main() == 0

    def state():
        with db.cursor() as cursor:
            cursor.execute("SELECT source, external_id, title, source_url FROM jobs ORDER BY id")
            rows = cursor.fetchall()
            cursor.execute("SELECT COUNT(*) FROM scraper_url_cache WHERE status = 'processed'")
            cached = cursor.fetchone()[0]
        return {
            "mysql": rows,
            "cache": cached,
            "raw": json.loads(raw.read_text(encoding="utf-8")),
            "processed": json.loads(processed.read_text(encoding="utf-8")),
        }

    return run, state


def test_second_run_adds_nothing_anywhere(collect):
    run, state = collect
    adapter = FakeAdapter(make_items(3))

    run(adapter)
    first = state()
    run(adapter)
    second = state()

    assert len(first["mysql"]) == 3 and first["cache"] == 3
    assert second["mysql"] == first["mysql"]  # mesmas linhas, mesma ordem, mesmos ids
    assert second["cache"] == 3
    assert len(second["raw"]) == len(first["raw"]) == 3
    assert len(second["processed"]) == len(first["processed"]) == 3


def test_many_runs_stay_stable_and_only_last_seen_moves(collect):
    run, state = collect
    adapter = FakeAdapter(make_items(2))

    run(adapter)
    first = state()
    for _ in range(3):
        run(adapter)
    last = state()

    assert len(last["mysql"]) == 2 and len(last["processed"]) == 2 and len(last["raw"]) == 2
    for before, after in zip(first["processed"], last["processed"]):
        assert after["first_seen_at"] == before["first_seen_at"]
        assert after["last_seen_at"] >= before["last_seen_at"]
        assert after["content_hash"] == before["content_hash"]


def test_order_change_and_tracking_params_do_not_duplicate(collect):
    run, state = collect
    items = make_items(3)
    run(FakeAdapter(items))

    shuffled = [dict(item, url=item["url"] + "?utm_source=newsletter") for item in reversed(items)]
    run(FakeAdapter(shuffled))
    after = state()

    assert len(after["mysql"]) == 3
    assert len(after["processed"]) == 3


def test_same_job_from_two_sources_in_one_run_is_stored_once(collect):
    run, state = collect
    item = make_items(1)[0]

    run(FakeAdapter([item]), FakeAdapter([dict(item)]))
    after = state()

    assert len(after["mysql"]) == 1 and len(after["processed"]) == 1


def test_duplicates_inside_a_single_batch_are_stored_once(collect):
    run, state = collect
    item = make_items(1)[0]

    run(FakeAdapter([item, dict(item), dict(item)]))
    after = state()

    assert len(after["mysql"]) == 1 and len(after["processed"]) == 1


def test_raw_payload_drift_updates_the_record_instead_of_adding_one(collect):
    """Fontes cujo id não se chama "id" (ex.: Arbeitnow usa "slug") não podem acumular cópias."""
    run, state = collect

    class SlugAdapter(FakeAdapter):
        source_slug = "arbeitnow"
        id_key = "slug"

    def items(note):
        return [{"slug": f"vaga-{n}", "link_vaga": f"https://arbeitnow.com/jobs/vaga-{n}", "title": f"Dev Python {n}",
                 "company": f"Empresa {n}", "posted_note": note} for n in (1, 2)]

    run(SlugAdapter(items("há 1 dia")))
    run(SlugAdapter(items("há 2 dias")))
    run(SlugAdapter(items("há 3 dias")))
    after = state()

    assert len(after["raw"]) == 2
    assert all(record["payload"]["posted_note"] == "há 3 dias" for record in after["raw"])
    assert len(after["mysql"]) == 2


def test_a_failing_mysql_write_can_be_repeated_without_duplicates(collect, monkeypatch):
    run, state = collect
    adapter = FakeAdapter(make_items(2))
    real_persist = main_module.persist_jobs_to_mysql

    monkeypatch.setattr(main_module, "persist_jobs_to_mysql", lambda jobs, **kw: 0)  # execução que falhou ao gravar
    run(adapter)
    assert state()["mysql"] == ()

    monkeypatch.setattr(main_module, "persist_jobs_to_mysql", real_persist)
    run(adapter)
    run(adapter)
    assert len(state()["mysql"]) == 2


# ---------- persist_raw: de onde vem o id de cada registro ----------

def raw_ids(tmp_path):
    return [r["external_id"] for r in json.loads((tmp_path / "raw.json").read_text(encoding="utf-8"))]


def test_persist_raw_prefers_the_adapter_id_then_id_key_then_url(tmp_path):
    from scraper.storage.json_store import persist_raw

    path = tmp_path / "raw.json"
    persist_raw(path, "x", [{"slug": "a", "id": 9, "url": "https://x.test/a"}], external_id_of=lambda i: i["slug"])
    persist_raw(path, "y", [{"id": 7, "url": "https://y.test/7"}])
    persist_raw(path, "z", [{"url": "https://z.test/1"}])
    persist_raw(path, "z", [{"link": "https://z.test/2", "extra": 1}])
    persist_raw(path, "w", [{"nada": "sem id nem url"}])

    ids = [r["external_id"] for r in json.loads(path.read_text(encoding="utf-8"))]
    assert ids[:4] == ["a", "7", "https://z.test/1", "https://z.test/2"]
    assert ids[4].startswith("sha256:")


def test_persist_raw_same_payload_twice_is_unchanged_and_changed_payload_is_updated(tmp_path):
    from scraper.storage.json_store import persist_raw

    path = tmp_path / "raw.json"
    item = {"slug": "a", "titulo": "um"}
    first = persist_raw(path, "x", [item], external_id_of=lambda i: i["slug"])
    again = persist_raw(path, "x", [item], external_id_of=lambda i: i["slug"])
    changed = persist_raw(path, "x", [{**item, "titulo": "dois"}], external_id_of=lambda i: i["slug"])

    assert (first["added"], again["unchanged"], changed["updated"]) == (1, 1, 1)
    assert len(json.loads(path.read_text(encoding="utf-8"))) == 1

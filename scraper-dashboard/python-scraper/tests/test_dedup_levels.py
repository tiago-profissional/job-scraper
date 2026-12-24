"""Deduplicação em 4 níveis na gravação do MySQL (banco temporário local)."""
from datetime import datetime, timedelta, timezone

import pytest

from scraper.models.job import NormalizedJob
from scraper.storage.mysql_store import persist_jobs_detailed, persist_jobs_to_mysql

DESCRIPTION = "Desenvolva APIs Python, revise código e colabore com o time. " * 6


def make_job(external_id="1", *, source="remotive", url=None, title="Desenvolvedor Python",
             company="Acme", description=DESCRIPTION, city="Fortaleza", state="Ceará", fetched=None):
    return NormalizedJob(
        source=source,
        source_url=url or f"https://{source}.example.com/jobs/{external_id}",
        external_id=external_id, title=title, company=company, description=description,
        city=city, state=state, fetched_at=fetched or datetime.now(timezone.utc),
    )


def rows(db, columns="id, source, external_id, title, description"):
    with db.cursor() as cursor:
        cursor.execute(f"SELECT {columns} FROM jobs ORDER BY id")
        return cursor.fetchall()


def test_new_job_is_inserted_and_identical_rerun_only_renews_fetched_at(db):
    first = persist_jobs_detailed([make_job(fetched=datetime(2026, 1, 1, tzinfo=timezone.utc))])
    again = persist_jobs_detailed([make_job(fetched=datetime(2026, 6, 1, tzinfo=timezone.utc))])

    assert (first.inserted, first.updated, first.unchanged) == (1, 0, 0)
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, 1)
    assert len(rows(db)) == 1
    assert rows(db, "fetched_at")[0][0].year == 2026 and rows(db, "fetched_at")[0][0].month == 6


def test_stored_jobs_without_content_hash_do_not_block_the_batch(db):
    # Vagas gravadas por versões antigas têm content_hash vazio no banco real
    persist_jobs_to_mysql([make_job("1"), make_job("2", title="Analista de Dados")])
    with db.cursor() as cursor:
        cursor.execute("UPDATE jobs SET content_hash = NULL")

    result = persist_jobs_detailed(
        [make_job("1"), make_job("2", title="Analista de Dados", description=DESCRIPTION + " Novo."),
         make_job("3", title="Vendedor")],
        raise_on_error=True,
    )

    assert (result.inserted, result.updated, result.unchanged) == (1, 1, 1)
    assert len(rows(db)) == 3


def test_level1_external_id_updates_a_changed_job_in_place(db):
    persist_jobs_to_mysql([make_job("7")])
    job_id = rows(db)[0][0]

    saved = persist_jobs_to_mysql([make_job("7", description=DESCRIPTION + " Benefício novo.")])

    assert saved == 1
    stored = rows(db)
    assert len(stored) == 1 and stored[0][0] == job_id and "Benefício novo" in stored[0][4]


def test_level1_external_id_survives_a_url_and_title_change(db):
    persist_jobs_to_mysql([make_job("7")])

    persist_jobs_to_mysql([make_job("7", url="https://remotive.example.com/novo/7",
                                    title="Desenvolvedor Python Pleno")])

    stored = rows(db, "title, source_url")
    assert list(stored) == [("Desenvolvedor Python Pleno", "https://remotive.example.com/novo/7")]


def test_level2_canonical_url_ignores_tracking_params_and_trailing_slash(db):
    persist_jobs_to_mysql([make_job(None, url="https://remotive.example.com/jobs/9")])

    result = persist_jobs_detailed([make_job(None, url="https://REMOTIVE.example.com/jobs/9/?utm_source=x",
                                             description=DESCRIPTION + " Mudou.")])

    assert (result.inserted, result.updated) == (0, 1) and len(rows(db)) == 1


def test_level3_same_content_from_another_source_is_a_duplicate(db):
    persist_jobs_to_mysql([make_job("1", source="remotive")])

    result = persist_jobs_detailed([make_job("A9", source="arbeitnow")])

    assert result.duplicates == 1 and result.by_level == {"content_hash": 1}
    assert [r[1] for r in rows(db)] == ["remotive"]


def test_level4_similar_title_same_company_and_place_is_a_duplicate(db):
    persist_jobs_to_mysql([make_job("1", source="remotive", title="Desenvolvedor Python Junior")])

    result = persist_jobs_detailed([
        make_job("2", source="arbeitnow", title="Desenvolvedor(a) Python Junior",
                 description="Outro texto bem diferente da mesma vaga. " * 8),
    ])

    assert result.duplicates == 1 and result.by_level == {"similarity": 1}
    assert len(rows(db)) == 1


@pytest.mark.parametrize("other_title", ["Analista de Dados II", "Analista de Dados Senior", "Analista de Dados 3"])
def test_level4_never_merges_different_levels_of_the_same_role(db, other_title):
    persist_jobs_to_mysql([make_job("1", source="remotive", title="Analista de Dados I")])

    result = persist_jobs_detailed([make_job("2", source="arbeitnow", title=other_title,
                                             description="Texto diferente. " * 30)])

    assert result.inserted == 1 and len(rows(db)) == 2


def test_different_company_or_city_is_never_similar(db):
    persist_jobs_to_mysql([make_job("1", source="remotive")])

    result = persist_jobs_detailed([
        make_job("2", source="arbeitnow", company="Outra", description="Texto A " * 40),
        make_job("3", source="arbeitnow", city="Recife", state="Pernambuco", description="Texto B " * 40),
    ])

    assert result.inserted == 2 and len(rows(db)) == 3


def test_same_source_same_title_with_another_id_is_not_a_second_job(db):
    persist_jobs_to_mysql([make_job("1")])

    result = persist_jobs_detailed([make_job("2", description=DESCRIPTION + " Outra versão.")])

    assert result.duplicates == 1 and len(rows(db)) == 1
    assert rows(db)[0][2] == "1"  # a vaga original ficou como estava


def test_duplicates_inside_one_batch_keep_the_first(db):
    result = persist_jobs_detailed([
        make_job("1"), make_job("1", description=DESCRIPTION + " x"), make_job("2", title="Vendedor"),
    ])

    assert (result.inserted, result.duplicates) == (2, 1) and len(rows(db)) == 2


def test_update_that_would_collide_with_another_stored_job_is_skipped(db):
    persist_jobs_to_mysql([make_job("1", title="Vendedor", description="Texto igual. " * 30)])
    persist_jobs_to_mysql([make_job("2", source="arbeitnow", company="Beta", title="Gerente",
                                    description="Texto da beta. " * 30)])
    # a vaga 2 da Beta passa a ter exatamente o conteúdo da vaga 1 da Acme (mesmo hash): conflito
    changed = make_job("2", source="arbeitnow", company="Acme", title="Vendedor",
                       description="Texto igual. " * 30)

    result = persist_jobs_detailed([changed], raise_on_error=True)

    assert (result.updated, result.duplicates) == (0, 1) and len(rows(db)) == 2


def test_many_reruns_never_duplicate_or_change_counts(db):
    jobs = [make_job(str(n), title=f"Desenvolvedor Python {n}", company=f"Empresa {n}") for n in range(5)]
    first = persist_jobs_detailed(jobs)
    for _ in range(3):
        again = persist_jobs_detailed(jobs)
        assert (again.inserted, again.updated, again.unchanged) == (0, 0, 5)
    assert first.inserted == 5 and len(rows(db)) == 5


def test_old_fetched_at_is_renewed_so_a_live_job_does_not_expire(db):
    old = datetime.now(timezone.utc) - timedelta(days=40)
    persist_jobs_to_mysql([make_job("1", fetched=old)])

    persist_jobs_to_mysql([make_job("1", fetched=datetime.now(timezone.utc))])

    age = rows(db, "TIMESTAMPDIFF(DAY, fetched_at, UTC_TIMESTAMP())")[0][0]
    assert age <= 1


def test_titles_that_are_only_somewhat_alike_stay_separate_jobs(db):
    persist_jobs_to_mysql([make_job("1", source="remotive", title="Desenvolvedor Python")])

    result = persist_jobs_detailed([make_job("2", source="arbeitnow", title="Desenvolvedor Java",
                                             description="Texto diferente. " * 30)])

    assert result.inserted == 1 and len(rows(db)) == 2

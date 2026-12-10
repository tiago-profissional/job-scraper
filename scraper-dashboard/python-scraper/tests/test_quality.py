"""Score de qualidade: faixas 75+ publica, 50-74 revisa, abaixo de 50 rejeita."""
from datetime import datetime, timezone

import pytest

from scraper import quality
from scraper.models.job import NormalizedJob


def make_job(**changes):
    values = dict(
        source="greenhouse", source_url="https://boards.greenhouse.io/acme/jobs/1",
        apply_url="https://boards.greenhouse.io/acme/jobs/1", title="Desenvolvedor Python Sênior",
        company="Acme", description="x" * 400, location="Brasil", work_mode="remote",
        seniority="senior", published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        fetched_at=datetime.now(timezone.utc),
    )
    return NormalizedJob(**{**values, **changes})


def test_thresholds():
    assert (quality.PUBLISH_MIN, quality.REVIEW_MIN) == (75, 50)
    assert [quality.decide(n) for n in (100, 75, 74, 50, 49, 0)] == [
        "publish", "publish", "review", "review", "reject", "reject",
    ]


def test_complete_job_scores_100():
    job = make_job(city="Recife", state="Pernambuco", employment_type="full_time", category="TI")
    assert quality.score_job(job).score == 100


def test_typical_complete_ats_job_is_published():
    result = quality.score_job(make_job())
    assert result.score >= 75 and result.decision == "publish"


@pytest.mark.parametrize("changes,expected", [
    ({"company": None, "apply_url": None, "published_at": None}, "review"),
    ({"company": None, "apply_url": None, "published_at": None, "description": "x" * 90,
      "location": None, "work_mode": None, "seniority": None}, "reject"),
    ({"description": "x" * 100, "apply_url": None, "published_at": None, "company": None}, "review"),
])
def test_incomplete_jobs_fall_to_review_or_reject(changes, expected):
    assert quality.score_job(make_job(**changes)).decision == expected


def test_each_criterion_is_independent_and_reported():
    base = quality.score_job(make_job()).score
    for field_name, drop in {
        "company": quality.POINTS["company"], "apply_url": quality.POINTS["apply_url"],
        "published_at": quality.POINTS["published_at"],
    }.items():
        result = quality.score_job(make_job(**{field_name: None}))
        assert base - result.score == drop and field_name in result.missing


def test_description_length_steps():
    scores = [quality.score_job(make_job(description="x" * n)).score for n in (10, 80, 150, 300)]
    assert scores == sorted(scores) and len(set(scores)) == 4


def test_location_priority_city_and_state_over_text_over_nothing():
    both = quality.score_job(make_job(city="Recife", state="Pernambuco")).score
    text = quality.score_job(make_job()).score
    none = quality.score_job(make_job(location=None, work_mode=None)).score
    assert both > text > none


def test_score_never_exceeds_100_or_goes_below_0():
    assert 0 <= quality.score_job(make_job(title="a", company=None, description="")).score <= 100

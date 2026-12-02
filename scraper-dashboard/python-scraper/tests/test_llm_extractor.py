from pathlib import Path
from unittest.mock import patch

import pytest

from scraper.enrichment.llm_extractor import (
    ExtractedJob,
    extract_job_from_html,
)
from scraper.normalization.job_normalizer import normalize_job
from scraper.parsing.html_cleaner import clean_html_for_llm
from scraper.validation.job_validator import validate_job

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("fixture_name", "url"),
    [
        ("inhire_job.html", "https://careers.inhire.app/jobs/python-brasil"),
        ("solides_job.html", "https://jobs.solides.jobs/job/backend-python"),
    ],
)
def test_extracts_and_normalizes_unknown_ats_job(fixture_name, url):
    page = (FIXTURES / fixture_name).read_text(encoding="utf-8")
    extracted = ExtractedJob(
        title="Desenvolvedor Python",
        company="Empresa Exemplo",
        description=(
            "Desenvolva APIs Python, participe de revisoes de codigo e colabore "
            "com o time de produto. A vaga oferece trabalho remoto no Brasil."
        ),
        apply_url=url,
        location="Remoto - Brasil",
        work_mode="remote",
        is_valid_job=True,
    )

    with patch(
        "scraper.enrichment.llm_extractor.generate_structured_output",
        return_value=extracted,
    ):
        raw_job = extract_job_from_html(url, page)

    normalized = normalize_job(raw_job)
    with patch(
        "scraper.validation.job_validator.check_url_alive",
        return_value=(True, ""),
    ):
        assert validate_job(normalized) == []
    assert normalized.source == "ats_discovery"
    assert str(normalized.source_url) == url
    assert normalized.apply_url == url
    assert normalized.fetched_at.tzinfo is not None
    assert normalized.content_hash


def test_rejected_page_is_marked_dead_without_returning_a_job():
    url = "https://careers.inhire.app/jobs/closed-role"
    page = (FIXTURES / "expired_job.html").read_text(encoding="utf-8")
    rejected = ExtractedJob(
        title="Vaga encerrada",
        company="Empresa Exemplo",
        description="A vaga foi encerrada.",
        is_valid_job=False,
        rejection_reason="The posting is closed.",
    )

    with (
        patch(
            "scraper.enrichment.llm_extractor.generate_structured_output",
            return_value=rejected,
        ),
        patch("scraper.enrichment.llm_extractor.upsert_url_status") as cache_status,
    ):
        assert extract_job_from_html(url, page) is None

    cache_status.assert_called_once_with(url, "dead", 200)


def test_extractor_rejects_application_url_not_present_in_source_html():
    url = "https://careers.inhire.app/jobs/python-brasil"
    page = (FIXTURES / "inhire_job.html").read_text(encoding="utf-8")
    extracted = ExtractedJob(
        title="Desenvolvedor Python",
        company="Empresa Exemplo",
        description="Desenvolva APIs Python e colabore com o time no Brasil.",
        apply_url="https://unrelated.example/apply",
        is_valid_job=True,
    )

    with patch(
        "scraper.enrichment.llm_extractor.generate_structured_output",
        return_value=extracted,
    ):
        raw_job = extract_job_from_html(url, page)

    assert raw_job.apply_url is None


def test_html_cleaner_removes_scripts_navigation_and_caps_text():
    cleaned = clean_html_for_llm(
        "<nav>menu</nav><script>secret()</script><main>Vaga Python</main>",
        max_length=5,
    )

    assert cleaned == "Vaga"

import httpx

from scraper.fetching import (
    breezy_client,
    lever_client,
    smartrecruiters_client,
    workable_client,
)
from scraper.models.job import RawJob
from scraper.normalization.job_normalizer import normalize_job
from scraper.sources.breezy import BreezyAdapter
from scraper.sources.company_boards import discover_company_boards
from scraper.sources.lever import LeverAdapter
from scraper.sources.smartrecruiters import SmartRecruitersAdapter
from scraper.sources.workable import WorkableAdapter
from scraper.validation import job_validator


def test_lever_client_requests_json_and_filters_non_target_jobs(monkeypatch):
    calls = []

    def fake_get_json_list(url, *, params, max_retries):
        calls.append((url, params, max_retries))
        return [
            {
                "id": "remote-1",
                "categories": {"location": "Remote - Brazil"},
                "descriptionPlain": "Build software remotely.",
            },
            {
                "id": "onsite-2",
                "categories": {"location": "Berlin"},
                "descriptionPlain": "On-site in Germany.",
            },
        ]

    monkeypatch.setattr(lever_client, "get_json_list", fake_get_json_list)

    assert lever_client.search_lever_jobs("creditas", max_retries=2)["jobs"] == [
        {
            "id": "remote-1",
            "categories": {"location": "Remote - Brazil"},
            "descriptionPlain": "Build software remotely.",
        }
    ]
    assert calls == [
        ("https://api.lever.co/v0/postings/creditas", {"mode": "json"}, 2)
    ]


def test_workable_and_breezy_clients_keep_public_target_jobs(monkeypatch):
    monkeypatch.setattr(
        workable_client,
        "get_json",
        lambda url, **kwargs: {
            "jobs": [
                {"id": "br", "location": "Recife, Brazil"},
                {"id": "remote", "location": "United States", "description": "Remote in Latam"},
                {"id": "eu", "location": "Berlin", "description": "On-site"},
            ]
        },
    )
    monkeypatch.setattr(
        breezy_client,
        "get_json_list",
        lambda url, **kwargs: [
            {"id": "br", "location": "Fortaleza, CE"},
            {"id": "unlisted-location"},
            {"id": "eu", "location": "Berlin"},
        ],
    )

    assert [job["id"] for job in workable_client.search_workable_jobs("aircall")["jobs"]] == [
        "br",
        "remote",
    ]
    assert [job["id"] for job in breezy_client.search_breezy_jobs("hackerone")["jobs"]] == [
        "br",
        "unlisted-location",
    ]


def test_smartrecruiters_client_fetches_public_job_details(monkeypatch):
    calls = []

    def fake_get_json(url, *, params=None, max_retries):
        calls.append((url, params, max_retries))
        if url.endswith("/postings"):
            return {
                "totalFound": 1,
                "content": [
                    {
                        "id": "posting-1",
                        "name": "Software Engineer",
                        "location": {"city": "Recife", "country": "Brazil"},
                        "ref": "https://api.smartrecruiters.com/v1/companies/acme/postings/posting-1",
                    }
                ],
            }
        return {
            "postingUrl": "https://jobs.smartrecruiters.com/acme/posting-1",
            "applyUrl": "https://jobs.smartrecruiters.com/acme/posting-1/apply",
            "jobAd": {
                "sections": {
                    "jobDescription": {
                        "title": "Description",
                        "text": "Build software for customers in Brazil.",
                    }
                }
            },
        }

    monkeypatch.setattr(smartrecruiters_client, "get_json", fake_get_json)
    monkeypatch.setattr(smartrecruiters_client.time, "sleep", lambda delay: None)

    response = smartrecruiters_client.search_smartrecruiters_jobs("acme")

    assert response["jobs"][0]["_description"] == (
        "Description\nBuild software for customers in Brazil."
    )
    assert response["jobs"][0]["postingUrl"].startswith("https://jobs.smartrecruiters.com/")
    assert calls == [
        (
            "https://api.smartrecruiters.com/v1/companies/acme/postings",
            {"limit": 100, "offset": 0},
            3,
        ),
        (
            "https://api.smartrecruiters.com/v1/companies/acme/postings/posting-1",
            None,
            3,
        ),
    ]


def test_breezy_fetch_extracts_official_jobposting_description(monkeypatch):
    class FakeResponse:
        text = (
            '<script type="application/ld+json">'
            '{"@type":"JobPosting","description":"<p>Remote software role in Brazil.</p>"}'
            "</script>"
        )

        def raise_for_status(self):
            pass

    calls = []
    monkeypatch.setattr("scraper.sources.breezy.time.sleep", lambda delay: None)

    def fake_get(url, *, headers, timeout):
        calls.append((url, headers["User-Agent"], timeout))
        return FakeResponse()

    monkeypatch.setattr("scraper.sources.breezy.httpx.get", fake_get)

    item = BreezyAdapter().fetch(
        {"url": "https://hackerone.breezy.hr/p/job-1", "_board_slug": "hackerone"}
    )

    assert item["description"] == "<p>Remote software role in Brazil.</p>"
    assert calls == [
        (
            "https://hackerone.breezy.hr/p/job-1",
            "VagasNordestinasBot/1.0 (+https://vagasnordestinas.com)",
            10.0,
        )
    ]


def test_404_company_boards_warn_and_continue(monkeypatch, capsys):
    sleeps = []

    def search(slug):
        if slug == "missing":
            request = httpx.Request("GET", "https://example.test/missing")
            response = httpx.Response(404, request=request)
            raise httpx.HTTPStatusError(
                "not found",
                request=request,
                response=response,
            )
        return {"jobs": [{"id": "active"}]}

    monkeypatch.setattr("scraper.sources.company_boards.time.sleep", sleeps.append)

    jobs = discover_company_boards("lever", ["missing", "active"], search)

    assert jobs == [{"id": "active", "_board_slug": "active"}]
    assert sleeps == [0.5]
    assert "Warning: lever company board 'missing' returned 404" in capsys.readouterr().out


def test_new_adapter_records_normalize_for_validation_and_mysql_fields(monkeypatch):
    sources = [
        (
            LeverAdapter(),
            {
                "_board_slug": "creditas",
                "id": "lever-1",
                "text": "Backend Engineer",
                "hostedUrl": "https://jobs.lever.co/creditas/lever-1",
                "applyUrl": "https://jobs.lever.co/creditas/lever-1/apply",
                "categories": {"location": "Remote - Brazil"},
                "descriptionPlain": "Remote software role open to candidates in Brazil. "
                "Build reliable services and collaborate with engineering teams.",
            },
        ),
        (
            SmartRecruitersAdapter(),
            {
                "_board_slug": "deliveryhero",
                "id": "smart-1",
                "name": "Backend Engineer",
                "postingUrl": "https://jobs.smartrecruiters.com/deliveryhero/smart-1",
                "applyUrl": "https://jobs.smartrecruiters.com/deliveryhero/smart-1/apply",
                "location": {"city": "Recife", "country": "Brazil"},
                "_description": "Software role in Brazil. Build reliable services and "
                "collaborate with engineering teams.",
            },
        ),
        (
            WorkableAdapter(),
            {
                "_board_slug": "aircall",
                "id": "workable-1",
                "title": "Backend Engineer",
                "url": "https://apply.workable.com/aircall/j/workable-1/",
                "application_url": "https://apply.workable.com/aircall/j/workable-1/",
                "location": "Remote - Brazil",
                "description": "Remote software role in Brazil. Build reliable services "
                "and collaborate with engineering teams.",
            },
        ),
        (
            BreezyAdapter(),
            {
                "_board_slug": "hackerone",
                "id": "breezy-1",
                "name": "Backend Engineer",
                "url": "https://hackerone.breezy.hr/p/breezy-1",
                "location": "Remote - Brazil",
                "description": "Remote software role in Brazil. Build reliable services "
                "and collaborate with engineering teams.",
            },
        ),
    ]

    def fake_check_url_alive(url, source=None, *, require_job_posting=True):
        assert url.startswith("https://")
        return True, ""

    monkeypatch.setattr(job_validator, "check_url_alive", fake_check_url_alive)

    for adapter, item in sources:
        raw: RawJob = adapter.parse(item)
        job = normalize_job(raw)

        assert job.source_url
        assert job.apply_url
        assert job.external_id
        assert job.title
        assert job.description
        assert job.fetched_at.tzinfo is not None
        assert job.content_hash
        assert job_validator.validate_job(job) == []

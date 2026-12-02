from unittest.mock import patch

from scraper.fetching.http_client import hash_url
from scraper.sources.ats_discovery import AtsDiscoveryAdapter


def test_discovery_filters_unsupported_and_cached_urls():
    cached_url = "https://jobs.lever.co/company/old-role"
    fresh_url = "https://jobs.ashbyhq.com/company/new-role"
    with (
        patch(
            "scraper.sources.ats_discovery.get_api_key",
            return_value="test-key",
        ),
        patch(
            "scraper.sources.ats_discovery.get_blocked_url_hashes",
            return_value={hash_url(cached_url)},
        ),
        patch(
            "scraper.sources.ats_discovery.get_existing_job_url_hashes",
            return_value=set(),
        ),
        patch(
            "scraper.sources.ats_discovery.get_approved_signatures",
            return_value=[],
        ),
        patch(
            "scraper.sources.ats_discovery.search_serper",
            return_value=[
                {"link": cached_url},
                {"link": fresh_url},
                {"link": "https://jobs.example.org/not-an-ats"},
            ],
        ),
    ):
        adapter = AtsDiscoveryAdapter()
        jobs = adapter.discover()

    assert jobs == [{"url": fresh_url}]
    assert adapter.metrics["urls_discovered"] == 3
    assert adapter.metrics["skipped_by_cache"] == 1


def test_discovery_without_api_keys_is_an_empty_optional_source():
    with patch(
        "scraper.sources.ats_discovery.get_api_key",
        return_value=None,
    ):
        assert AtsDiscoveryAdapter().discover() == []

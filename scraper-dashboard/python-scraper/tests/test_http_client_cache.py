from unittest.mock import Mock, patch

import httpx

from scraper.fetching.http_client import check_url_alive, hash_url


def test_blocked_url_hash_skips_http_request():
    url = "https://jobs.example.com/role/123"

    with patch("scraper.fetching.http_client.httpx.get") as mock_get:
        assert check_url_alive(url, blocked_hashes={hash_url(url)}) == (
            False,
            "blocked_url_hash",
        )

    mock_get.assert_not_called()


def test_approved_visible_text_signature_marks_learned_soft_404():
    url = "https://jobs.example.com/role/123"
    response = Mock(
        status_code=200,
        url=url,
        text="<html><body>Positions are currently unavailable</body></html>",
    )
    response.headers = {"Content-Type": "text/html"}

    with patch("scraper.fetching.http_client.httpx.get", return_value=response):
        assert check_url_alive(
            url,
            require_job_posting=False,
            approved_signatures=[
                {
                    "domain": "jobs.example.com",
                    "pattern_type": "visible_text",
                    "pattern_value": "positions are currently unavailable",
                }
            ],
        ) == (False, "soft_404_learned_signature")


def test_domain_is_skipped_after_five_consecutive_failures():
    url = "https://jobs.example.com/role/123"
    failures: dict[str, int] = {}

    with patch(
        "scraper.fetching.http_client.httpx.get",
        side_effect=httpx.TimeoutException("request timed out"),
    ) as mock_get:
        for _ in range(5):
            assert check_url_alive(url, domain_failures=failures) == (
                False,
                "dead_link_timeout",
            )
        assert check_url_alive(
            "https://jobs.example.com/role/456",
            domain_failures=failures,
        ) == (False, "domain_failure_limit")

    assert mock_get.call_count == 5

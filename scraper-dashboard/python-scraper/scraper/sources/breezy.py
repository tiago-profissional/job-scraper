import json
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from scraper.config import ATS_COMPANIES
from scraper.fetching.breezy_client import search_breezy_jobs
from scraper.fetching.http_client import DEFAULT_HEADERS
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter
from scraper.sources.company_boards import discover_company_boards


def _job_posting_description(page: str) -> str:
    soup = BeautifulSoup(page, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text())
        except json.JSONDecodeError:
            continue
        records = data if isinstance(data, list) else [data]
        for record in records:
            if not isinstance(record, dict):
                continue
            schema_type = record.get("@type")
            if schema_type == "JobPosting" and isinstance(record.get("description"), str):
                return record["description"]
    return ""


class BreezyAdapter(JobSourceAdapter):
    source_slug = "breezy"

    def discover(self) -> list[dict]:
        return discover_company_boards(
            self.source_slug,
            ATS_COMPANIES[self.source_slug],
            search_breezy_jobs,
            on_transient=self.record_transient_error,
        )

    def fetch(self, item: dict) -> dict:
        if item.get("description"):
            return item

        url = item.get("url")
        if not isinstance(url, str) or not url:
            return item

        time.sleep(0.5)
        try:
            response = httpx.get(url, headers=DEFAULT_HEADERS, timeout=10.0)
            response.raise_for_status()
        except httpx.HTTPStatusError as err:
            if err.response.status_code == 404:
                print(f"Warning: Breezy job page '{url}' returned 404; skipping details.")
                return item
            raise

        return {**item, "description": _job_posting_description(response.text)}

    def parse(self, item: dict) -> RawJob:
        slug = item.get("_board_slug", "")
        source_url = item.get("url", "")
        company = item.get("company")
        if isinstance(company, dict):
            company = company.get("name")
        location = item.get("location") or item.get("locations") or ""
        if isinstance(location, dict):
            location = ", ".join(str(part) for part in location.values() if part)
        elif isinstance(location, list):
            location = ", ".join(str(part) for part in location)
        job_type = item.get("type")
        if isinstance(job_type, dict):
            job_type = job_type.get("name")

        return RawJob(
            source=self.source_slug,
            source_url=source_url,
            apply_url=item.get("apply_url") or source_url,
            external_id=self.source_external_id(item),
            title=item.get("name") or item.get("title", ""),
            company=company or slug.replace("-", " ").title(),
            description=item.get("description") or "",
            location=str(location),
            location_area=[],
            employment_type=job_type,
            published_at=item.get("published_date"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("id") or raw_job.get("friendly_id")
        slug = raw_job.get("_board_slug", "")
        return f"{slug}:{job_id}" if job_id is not None else None

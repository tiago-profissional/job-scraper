from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.config import ATS_COMPANIES
from scraper.fetching.workable_client import search_workable_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter
from scraper.sources.company_boards import discover_company_boards


def _location_text(value: object) -> str:
    if isinstance(value, dict):
        return ", ".join(str(part) for part in value.values() if part)
    if isinstance(value, list):
        return ", ".join(_location_text(item) for item in value)
    return str(value or "")


class WorkableAdapter(JobSourceAdapter):
    source_slug = "workable"

    def discover(self) -> list[dict]:
        return discover_company_boards(
            self.source_slug,
            ATS_COMPANIES[self.source_slug],
            search_workable_jobs,
            on_transient=self.record_transient_error,
        )

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        slug = item.get("_board_slug", "")
        shortcode = item.get("shortcode") or item.get("id")
        source_url = item.get("url") or item.get("application_url")
        if not source_url and shortcode:
            source_url = f"https://apply.workable.com/{slug}/j/{shortcode}/"
        company = item.get("company") or item.get("account_name")
        if isinstance(company, dict):
            company = company.get("name")
        location = item.get("location") or item.get("locations") or ""
        if not location and item.get("telecommuting"):
            location = "Remote"

        return RawJob(
            source=self.source_slug,
            source_url=source_url or "",
            apply_url=item.get("application_url") or source_url,
            external_id=self.source_external_id(item),
            title=item.get("title") or item.get("full_title", ""),
            company=company or slug.replace("-", " ").title(),
            description=item.get("description") or item.get("description_plain", ""),
            location=_location_text(location),
            location_area=[],
            work_mode="remote" if item.get("telecommuting") else None,
            employment_type=item.get("employment_type"),
            published_at=item.get("created_at") or item.get("published_at"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("shortcode") or raw_job.get("id")
        slug = raw_job.get("_board_slug", "")
        return f"{slug}:{job_id}" if job_id is not None else None

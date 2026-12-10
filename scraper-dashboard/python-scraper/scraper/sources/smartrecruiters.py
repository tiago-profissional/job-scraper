from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.config import ATS_COMPANIES
from scraper.fetching.smartrecruiters_client import search_smartrecruiters_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter
from scraper.sources.company_boards import discover_company_boards


def _location_text(value: object) -> str:
    if isinstance(value, dict):
        return ", ".join(str(part) for part in value.values() if part)
    if isinstance(value, list):
        return ", ".join(_location_text(item) for item in value)
    return str(value or "")


class SmartRecruitersAdapter(JobSourceAdapter):
    source_slug = "smartrecruiters"

    def discover(self) -> list[dict]:
        return discover_company_boards(
            self.source_slug,
            ATS_COMPANIES[self.source_slug],
            search_smartrecruiters_jobs,
            on_transient=self.record_transient_error,
        )

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        slug = item.get("_board_slug", "")
        company = item.get("company")
        if isinstance(company, dict):
            company = company.get("name")
        job_id = self.source_external_id(item)
        source_url = (
            item.get("postingUrl")
            or (f"https://jobs.smartrecruiters.com/{slug}/{item.get('id')}" if job_id else "")
        )
        published_at = item.get("releasedDate")
        if isinstance(published_at, str) and published_at and "T" not in published_at:
            published_at = f"{published_at}T00:00:00+00:00"

        return RawJob(
            source=self.source_slug,
            source_url=source_url,
            apply_url=item.get("applyUrl") or source_url,
            external_id=job_id,
            title=item.get("name") or item.get("title", ""),
            company=company or slug.replace("-", " ").title(),
            description=item.get("_description") or "",
            location=_location_text(item.get("location")),
            location_area=[],
            employment_type=(
                item.get("typeOfEmployment", {}).get("label")
                if isinstance(item.get("typeOfEmployment"), dict)
                else None
            ),
            published_at=published_at,
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("id")
        slug = raw_job.get("_board_slug", "")
        return f"{slug}:{job_id}" if job_id is not None else None

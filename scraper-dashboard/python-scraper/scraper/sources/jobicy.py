from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.errors import describe_error, is_transient
from scraper.fetching.jobicy_client import search_jobicy_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter

EMPLOYMENT_TYPES = {
    "full-time": "full_time",
    "part-time": "part_time",
    "contract": "contract",
    "freelance": "contract",
    "internship": "internship",
}


class JobicyAdapter(JobSourceAdapter):
    """Uso permitido pela Jobicy com crédito visível e candidatura pelo link dela."""

    source_slug = "jobicy"

    def discover(self) -> list[dict]:
        try:
            jobs = search_jobicy_jobs().get("jobs") or []
        except Exception as err:
            print(f"Error fetching Jobicy jobs: {describe_error(err)}")
            if is_transient(err):
                self.record_transient_error(f"jobicy: {describe_error(err)}")
            return []
        return [job for job in jobs if isinstance(job, dict)]

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        types = item.get("jobTypeSlugs") or []
        return RawJob(
            source=self.source_slug,
            source_url=item.get("url", ""),
            apply_url=item.get("url"),
            external_id=self.source_external_id(item),
            title=item.get("jobTitle", ""),
            company=item.get("companyName", ""),
            description=item.get("jobDescription", ""),
            location=" ".join((item.get("jobGeo") or "").split()),
            work_mode="remote",
            employment_type=EMPLOYMENT_TYPES.get(types[0]) if types else None,
            published_at=item.get("pubDate"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("id")
        return str(job_id) if job_id is not None else None

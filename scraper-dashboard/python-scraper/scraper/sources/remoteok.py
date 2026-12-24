from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.errors import describe_error, is_transient
from scraper.fetching.job_scope import accepts_brazil
from scraper.fetching.remoteok_client import search_remoteok_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter


class RemoteOkAdapter(JobSourceAdapter):
    """A API exige citar o Remote OK e linkar a página dele sem `nofollow`."""

    source_slug = "remoteok"

    def discover(self) -> list[dict]:
        try:
            jobs = search_remoteok_jobs()
        except Exception as err:
            print(f"Error fetching Remote OK jobs: {describe_error(err)}")
            if is_transient(err):
                self.record_transient_error(f"remoteok: {describe_error(err)}")
            return []
        return [job for job in jobs if accepts_brazil(job.get("location"))]

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        return RawJob(
            source=self.source_slug,
            source_url=item.get("url", ""),
            apply_url=item.get("url"),
            external_id=self.source_external_id(item),
            title=item.get("position", ""),
            company=item.get("company") or "",
            description=item.get("description") or "",
            location=item.get("location"),
            work_mode="remote",
            published_at=item.get("date"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("id")
        return str(job_id) if job_id is not None else None

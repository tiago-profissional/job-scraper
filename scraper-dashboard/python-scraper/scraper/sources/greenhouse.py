from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.config import NORTHEAST_ONLY_BOARDS
from scraper.fetching.greenhouse_client import (
    GREENHOUSE_BOARD_SLUGS,
    search_greenhouse_jobs,
)
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter
from scraper.sources.company_boards import (
    board_accepts,
    board_area,
    discover_company_boards,
    is_remote_in_brazil,
)


def _location(item: dict) -> str:
    value = item.get("location")
    return (value.get("name") or "") if isinstance(value, dict) else str(value or "")


class GreenhouseAdapter(JobSourceAdapter):
    source_slug = "greenhouse"

    def discover(self) -> list[dict]:
        jobs = discover_company_boards(
            self.source_slug,
            GREENHOUSE_BOARD_SLUGS,
            search_greenhouse_jobs,
            on_transient=self.record_transient_error,
        )
        return [
            job
            for job in jobs
            if board_accepts(
                self.source_slug, job["_board_slug"], job.get("title") or "", _location(job)
            )
        ]

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        location = _location(item)
        board_slug = item.get("_board_slug", "")
        company = (
            NORTHEAST_ONLY_BOARDS[self.source_slug].get(board_slug)
            or item.get("company_name")
            or board_slug.replace("-", " ").title()
        )
        url = item.get("absolute_url", "")
        host = urlsplit(url).hostname or ""
        if board_slug in NORTHEAST_ONLY_BOARDS[self.source_slug] and not host.endswith("greenhouse.io"):
            # A SumUp devolve o site dela; o endereço do Greenhouse leva à mesma vaga
            url = f"https://job-boards.greenhouse.io/{board_slug}/jobs/{item.get('id')}"
        return RawJob(
            source=self.source_slug,
            source_url=url,
            external_id=self.source_external_id(item),
            title=item.get("title", ""),
            company=company,
            description=item.get("content", ""),
            location=location,
            location_area=board_area(self.source_slug, board_slug, location),
            work_mode="remote" if is_remote_in_brazil(location) else None,
            published_at=item.get("updated_at"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("id")
        board_slug = raw_job.get("_board_slug", "")
        return f"{board_slug}:{job_id}" if job_id is not None else None

from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.config import ATS_COMPANIES, NORTHEAST_ONLY_BOARDS
from scraper.fetching.lever_client import search_lever_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter
from scraper.sources.company_boards import board_accepts, board_area, discover_company_boards


class LeverAdapter(JobSourceAdapter):
    source_slug = "lever"

    def discover(self) -> list[dict]:
        jobs = discover_company_boards(
            self.source_slug,
            ATS_COMPANIES[self.source_slug],
            search_lever_jobs,
            on_transient=self.record_transient_error,
        )
        return [
            job
            for job in jobs
            if board_accepts(
                self.source_slug,
                job["_board_slug"],
                job.get("text") or "",
                str((job.get("categories") or {}).get("location") or ""),
                remote=job.get("workplaceType") == "remote",
            )
        ]

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        slug = item.get("_board_slug", "")
        categories = item.get("categories")
        categories = categories if isinstance(categories, dict) else {}
        job_id = self.source_external_id(item)
        source_url = item.get("hostedUrl") or item.get("applyUrl")
        if not source_url and job_id:
            source_url = f"https://jobs.lever.co/{slug}/{job_id}"

        created_at = item.get("createdAt")
        published_at = created_at
        if isinstance(created_at, (int, float)):
            published_at = datetime.fromtimestamp(
                created_at / 1000,
                tz=timezone.utc,
            ).isoformat()

        workplace = item.get("workplaceType")
        location = categories.get("location") or categories.get("allLocations") or ""
        if not location and isinstance(workplace, str) and "remote" in workplace.lower():
            location = "Remote"

        return RawJob(
            source=self.source_slug,
            source_url=source_url or "",
            apply_url=item.get("applyUrl") or source_url,
            external_id=job_id,
            title=item.get("text") or item.get("title", ""),
            company=NORTHEAST_ONLY_BOARDS[self.source_slug].get(slug)
            or item.get("company")
            or slug.replace("-", " ").title(),
            description=item.get("descriptionPlain") or item.get("description", ""),
            location=str(location),
            location_area=board_area(self.source_slug, slug, str(location)),
            work_mode=workplace if isinstance(workplace, str) else None,
            employment_type=categories.get("commitment"),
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

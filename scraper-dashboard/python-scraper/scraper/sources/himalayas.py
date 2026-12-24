from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.errors import describe_error, is_transient
from scraper.fetching.himalayas_client import MAX_PAGES, search_himalayas_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter

EMPLOYMENT_TYPES = {
    "full time": "full_time",
    "part time": "part_time",
    "contractor": "contract",
    "temporary": "contract",
    "intern": "internship",
}


def _iso(timestamp: object) -> str | None:
    if not isinstance(timestamp, (int, float)):
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


class HimalayasAdapter(JobSourceAdapter):
    """Termos: citar a fonte, manter o applicationLink intacto e não repassar as vagas
    a outros sites nem publicá-las como JobPosting (Google Jobs)."""

    source_slug = "himalayas"

    def discover(self) -> list[dict]:
        jobs: dict[str, dict] = {}
        for page in range(1, MAX_PAGES + 1):
            try:
                batch = search_himalayas_jobs(page)
            except Exception as err:  # fica com as páginas já recebidas
                print(f"Error fetching Himalayas page {page}: {describe_error(err)}")
                if is_transient(err):
                    self.record_transient_error(f"himalayas: {describe_error(err)}")
                break
            if not batch:
                break
            for job in batch:  # as páginas podem repetir vagas entre si
                if job.get("guid") and not self._expired(job):
                    jobs.setdefault(job["guid"], job)
        return list(jobs.values())

    @staticmethod
    def _expired(job: dict) -> bool:
        expiry = job.get("expiryDate")
        return isinstance(expiry, (int, float)) and expiry < datetime.now(timezone.utc).timestamp()

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        return RawJob(
            source=self.source_slug,
            source_url=item.get("guid", ""),
            apply_url=item.get("applicationLink"),
            external_id=self.source_external_id(item),
            title=item.get("title", ""),
            company=item.get("companyName") or "",
            description=item.get("description") or "",
            location=", ".join(item.get("locationRestrictions") or []) or "Worldwide",
            work_mode="remote",
            employment_type=EMPLOYMENT_TYPES.get((item.get("employmentType") or "").lower()),
            published_at=_iso(item.get("pubDate")),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        # O guid é a URL da vaga; só o caminho cabe com folga na coluna de 255
        guid = raw_job.get("guid")
        return urlsplit(guid).path.removeprefix("/companies/")[:255] if guid else None

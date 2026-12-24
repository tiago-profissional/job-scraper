import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

from scraper.errors import describe_error, is_transient
from scraper.fetching.job_scope import accepts_brazil
from scraper.fetching.weworkremotely_client import search_weworkremotely_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter

EMPLOYMENT_TYPES = {
    "full-time": "full_time",
    "part-time": "part_time",
    "contract": "contract",
    "internship": "internship",
}


# "Anywhere in the World" no campo de região, mas restrita no título
_RESTRICTED_TITLE = re.compile(r"\b(US|USA|UK|EU|EMEA|APAC|Canada|TS/SCI)\b|\bU\.S\.")


def _parse_date(value: str | None) -> datetime | None:
    try:
        return parsedate_to_datetime(value or "")
    except (TypeError, ValueError):
        return None


class WeWorkRemotelyAdapter(JobSourceAdapter):
    """Só o RSS público, que pede atribuição com link para o We Work Remotely."""

    source_slug = "weworkremotely"

    def discover(self) -> list[dict]:
        try:
            jobs = search_weworkremotely_jobs()
        except Exception as err:
            print(f"Error fetching We Work Remotely RSS: {describe_error(err)}")
            if is_transient(err):
                self.record_transient_error(f"weworkremotely: {describe_error(err)}")
            return []
        return [job for job in jobs if self._open_to_brazil(job) and not self._expired(job)]

    @staticmethod
    def _open_to_brazil(job: dict) -> bool:
        # "Anywhere in the World" pode vir com a lista de países aceitos; ela é que vale
        return accepts_brazil(job.get("country") or job.get("region")) and not (
            _RESTRICTED_TITLE.search(job.get("title") or "")
        )

    @staticmethod
    def _expired(job: dict) -> bool:
        expires = _parse_date(job.get("expires_at"))
        return expires is not None and expires < datetime.now(timezone.utc)

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        # O título do RSS vem como "Empresa: Cargo"
        company, separator, title = item.get("title", "").partition(": ")
        if not separator:
            company, title = "", company
        published = _parse_date(item.get("pubDate"))
        return RawJob(
            source=self.source_slug,
            source_url=item.get("guid") or item.get("link", ""),
            apply_url=item.get("link") or item.get("guid"),
            external_id=self.source_external_id(item),
            title=title,
            company=company,
            description=item.get("description", ""),
            location=item.get("region"),
            work_mode="remote",
            employment_type=EMPLOYMENT_TYPES.get(item.get("type", "").lower()),
            published_at=published.isoformat() if published else None,
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        slug = urlsplit(raw_job.get("guid") or "").path.rstrip("/").rsplit("/", 1)[-1]
        return slug[:255] or None

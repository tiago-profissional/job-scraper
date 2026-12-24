from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.config import QUICKIN_COMPANIES
from scraper.fetching.quickin_client import search_quickin_jobs
from scraper.models.job import RawJob
from scraper.normalization.area_from_title import area_from_title
from scraper.normalization.brazil_location import location_area, state_code
from scraper.sources.base import JobSourceAdapter
from scraper.sources.company_boards import TALENT_POOL, discover_company_boards

EMPLOYMENT_TYPES = {
    "clt": "full_time",
    "pj": "contract",
    "estágio": "internship",
    "estagio": "internship",
    "temporário": "contract",
}


class QuickinAdapter(JobSourceAdapter):
    """ATS brasileiro: vagas publicadas nas páginas de carreiras das empresas listadas."""

    source_slug = "quickin"

    def discover(self) -> list[dict]:
        jobs = discover_company_boards(
            self.source_slug,
            list(QUICKIN_COMPANIES),
            search_quickin_jobs,
            on_transient=self.record_transient_error,
        )
        return [job for job in jobs if not TALENT_POOL.search(job.get("title") or "")]

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        slug = item.get("_board_slug", "")
        url = item.get("career_url") or f"https://jobs.quickin.io/{slug}/jobs/{item.get('_id')}"
        contract = (item.get("contract_id") or {}).get("name") or ""
        city, state = item.get("city"), state_code(item.get("region"))
        description = "".join(
            f"<h3>{heading}</h3>{item[field]}" if heading else item[field]
            for heading, field in (("", "description"), ("Requisitos", "requirements"),
                                   ("Benefícios", "benefits"))
            if item.get(field)
        )
        return RawJob(
            source=self.source_slug,
            source_url=url,
            apply_url=url,
            external_id=self.source_external_id(item),
            title=item.get("title", ""),
            company=self._company(item, slug),
            description=description,
            location=", ".join(part for part in (city, item.get("region")) if part),
            location_area=location_area(state, city),
            work_mode=item.get("workplace_type"),
            employment_type=EMPLOYMENT_TYPES.get(contract.strip().lower()),
            category=area_from_title(item.get("title")),
            published_at=item.get("created_at"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    @staticmethod
    def _company(item: dict, slug: str) -> str:
        """Nome da unidade, se houver; códigos internos ("20004 INT") dão lugar ao da empresa."""
        name = ((item.get("company_id") or {}).get("name") or "").strip()
        if name and not name[0].isdigit():
            return name
        return QUICKIN_COMPANIES[slug][1] if slug in QUICKIN_COMPANIES else ""

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("_id")
        return str(job_id) if job_id is not None else None

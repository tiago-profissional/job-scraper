from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from scraper.fetching.adzuna_client import search_jobs
from scraper.models.job import RawJob
from scraper.sources.base import JobSourceAdapter


NORDESTE_STATES = (
    "Alagoas",
    "Bahia",
    "Ceará",
    "Maranhão",
    "Paraíba",
    "Pernambuco",
    "Piauí",
    "Rio Grande do Norte",
    "Sergipe",
)
RESULTS_PER_PAGE = 50

# A Adzuna devolve alguns estados sem acento.
ACCENTED_STATES = {
    "Ceara": "Ceará",
    "Maranhao": "Maranhão",
    "Paraiba": "Paraíba",
    "Piaui": "Piauí",
}


def _content_key(item: dict) -> tuple[str, str, str]:
    values = (
        item.get("title"),
        (item.get("company") or {}).get("display_name"),
        (item.get("location") or {}).get("display_name"),
    )
    return tuple(" ".join((value or "").split()).casefold() for value in values)


def _clean_link(url: str) -> str:
    """Remove utm_* e app_*: a Adzuna coloca o ID do app em utm_source."""
    parts = urlsplit(url)
    query = [
        (name, value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
        if not name.lower().startswith(("utm_", "app_"))
    ]
    return urlunsplit(parts._replace(query=urlencode(query)))


class AdzunaAdapter(JobSourceAdapter):
    source_slug = "adzuna"

    def discover(self, max_pages: int = 1) -> list[dict]:
        """Busca até max_pages páginas de 50 vagas em cada estado do Nordeste."""
        all_items: list[dict] = []
        seen_ids: set[str] = set()
        seen_content: set[tuple[str, str, str]] = set()

        for state in NORDESTE_STATES:
            for page in range(1, max_pages + 1):
                try:
                    response = search_jobs(
                        where=state,
                        page=page,
                        results_per_page=RESULTS_PER_PAGE,
                    )
                except Exception as err:
                    # Só o tipo: a mensagem do httpx inclui a URL com as chaves.
                    print(f"Error fetching {state} page {page}: {type(err).__name__}")
                    break

                results = response.get("results", [])
                for item in results:
                    ext_id = self.source_external_id(item)
                    content = _content_key(item)
                    if ext_id in seen_ids or content in seen_content:
                        continue
                    if ext_id:
                        seen_ids.add(ext_id)
                    seen_content.add(content)
                    all_items.append(item)

                if len(results) < RESULTS_PER_PAGE:
                    break

        return all_items

    def fetch(self, item: dict) -> dict:
        # main.py grava este retorno no JSON bruto, então o link sai limpo daqui
        if not item.get("redirect_url"):
            return item
        return {**item, "redirect_url": _clean_link(item["redirect_url"])}

    def parse(self, item: dict) -> RawJob:
        location = item.get("location") or {}
        # area: [país, região, estado, cidade, bairro?]
        area = list(location.get("area") or [])
        if len(area) >= 3:
            area[2] = ACCENTED_STATES.get(area[2], area[2])
        # display_name: "Cidade, Estado" (o estado é o último trecho)
        head, separator, tail = (location.get("display_name") or "").rpartition(", ")
        display_name = head + separator + ACCENTED_STATES.get(tail, tail)

        return RawJob(
            source=self.source_slug,
            source_url=_clean_link(item.get("redirect_url", "")),
            external_id=self.source_external_id(item),
            title=item.get("title", ""),
            company=(item.get("company") or {}).get("display_name", ""),
            description=item.get("description", ""),
            location=display_name,
            location_area=area,
            published_at=item.get("created"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        p = urlsplit(str(url))
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("id")
        return str(job_id) if job_id is not None else None


if __name__ == "__main__":
    from scraper.normalization.job_normalizer import normalize_job

    adapter = AdzunaAdapter()
    items = adapter.discover()
    print(f"Jobs found: {len(items)}")

    for item in items:
        raw = adapter.parse(adapter.fetch(item))
        job = normalize_job(raw)
        print(
            f"{job.title} | {job.company!r} | {job.city} / {job.state} | "
            f"{job.published_at} | {job.seniority} | {job.work_mode} | {job.technologies}"
        )
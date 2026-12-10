import os
import time
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from scraper.errors import describe_error, is_transient
from scraper.deduplication.deduplicator import content_key
from scraper.fetching.adzuna_client import search_jobs
from scraper.fetching.job_scope import MAX_JOB_AGE_DAYS, NORTHEAST_STATES
from scraper.models.job import RawJob
from scraper.normalization.area_from_title import area_from_title
from scraper.normalization.job_normalizer import normalize_job
from scraper.sources.base import JobSourceAdapter
from scraper.validation.job_validator import validate_job

RESULTS_PER_PAGE = 50
MAX_JOBS = 5000
MAX_CALLS = 150  # teto e valor padrão de chamadas por rodada
MAX_CALLS_ENV = "ADZUNA_MAX_CALLS"
PAUSE_SECONDS = 3
MAX_PAGE_ATTEMPTS = 6  # falhas 5xx da Adzuna já se resolveram na 4ª tentativa
REFUSAL_STATUS_CODES = {401, 403, 429}  # limite de uso ou acesso negado

# A Adzuna devolve alguns estados sem acento.
ACCENTED_STATES = {
    "Ceara": "Ceará",
    "Maranhao": "Maranhão",
    "Paraiba": "Paraíba",
    "Piaui": "Piauí",
}

# category.tag da Adzuna -> área exibida no portal. Sem uma tag desta lista
# ("unknown", por exemplo), a área é deduzida pelo título.
AREAS = {
    "accounting-finance-jobs": "Finanças",
    "admin-jobs": "Administrativo",
    "charity-voluntary-jobs": "Social",
    "consultancy-jobs": "Consultoria",
    "creative-design-jobs": "Design",
    "customer-services-jobs": "Atendimento",
    "domestic-help-cleaning-jobs": "Limpeza",
    "energy-oil-gas-jobs": "Energia",
    "engineering-jobs": "Engenharia",
    "graduate-jobs": "Estágio",
    "healthcare-nursing-jobs": "Saúde",
    "hospitality-catering-jobs": "Hotelaria",
    "hr-jobs": "RH",
    "it-jobs": "Tecnologia",
    "legal-jobs": "Jurídico",
    "logistics-warehouse-jobs": "Logística",
    "maintenance-jobs": "Manutenção",
    "manufacturing-jobs": "Indústria",
    "pr-advertising-marketing-jobs": "Marketing",
    "property-jobs": "Imobiliário",
    "retail-jobs": "Varejo",
    "sales-jobs": "Vendas",
    "scientific-qa-jobs": "Qualidade",
    "social-work-jobs": "Social",
    "teaching-jobs": "Educação",
    "trade-construction-jobs": "Construção",
    "travel-jobs": "Turismo",
}


def _clean_link(url: str) -> str:
    """Remove utm_* e app_*: a Adzuna coloca o ID do app em utm_source."""
    parts = urlsplit(url)
    query = [
        (name, value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
        if not name.lower().startswith(("utm_", "app_"))
    ]
    return urlunsplit(parts._replace(query=urlencode(query)))


def configured_max_calls() -> int:
    """Chamadas por rodada: `ADZUNA_MAX_CALLS`, entre uma volta pelos estados e 150.

    O piso é o número de estados do Nordeste, para toda rodada passar por todos
    eles (a busca alterna um estado por chamada). Valor ausente ou inválido usa 150.
    """
    raw = os.getenv(MAX_CALLS_ENV, "").strip()
    value = int(raw) if raw.isdigit() else MAX_CALLS
    return max(len(NORTHEAST_STATES), min(value, MAX_CALLS))


class AdzunaAdapter(JobSourceAdapter):
    source_slug = "adzuna"

    def discover(self, max_jobs: int = MAX_JOBS, max_calls: int | None = None) -> list[dict]:
        """Vagas de todas as áreas no Nordeste, alternando os estados a cada página.

        Só entram vagas únicas que passam na validação, para o teto contar
        vagas publicáveis.
        """
        max_calls = configured_max_calls() if max_calls is None else max_calls
        items: list[dict] = []
        seen_links: set[str] = set()
        seen_content: set[tuple] = set()
        next_page = {state: 1 for state in NORTHEAST_STATES}
        failures: Counter = Counter()
        calls = 0
        refused = False

        while next_page and not refused and len(items) < max_jobs and calls < max_calls:
            for state in list(next_page):
                if len(items) >= max_jobs or calls >= max_calls:
                    break
                if calls:
                    time.sleep(PAUSE_SECONDS)
                calls += 1
                page = next_page[state]

                try:
                    response = search_jobs(
                        what="",
                        where=state,
                        page=page,
                        results_per_page=RESULTS_PER_PAGE,
                        max_days_old=MAX_JOB_AGE_DAYS,
                        max_retries=1,  # cada tentativa conta como uma chamada
                    )
                    results = response["results"]
                except Exception as err:
                    # Só o tipo: a mensagem do httpx inclui a URL com as chaves.
                    print(f"Error fetching {state} page {page}: {type(err).__name__}")
                    status = getattr(getattr(err, "response", None), "status_code", None)
                    if status in REFUSAL_STATUS_CODES:
                        print("Adzuna recusou a busca; mantendo as vagas já recebidas.")
                        if is_transient(err):  # 429: limite de uso, vale tentar mais tarde
                            self.record_transient_error(f"adzuna {state}: {describe_error(err)}")
                        refused = True
                        break
                    failures[state] += 1
                    if failures[state] >= MAX_PAGE_ATTEMPTS:
                        if is_transient(err):
                            self.record_transient_error(f"adzuna {state}: {describe_error(err)}")
                        del next_page[state]
                    continue

                failures[state] = 0
                for item in results:
                    if len(items) >= max_jobs:
                        break
                    job = self._publishable(item)
                    if job is None:
                        continue
                    link = urlsplit(str(job.source_url)).path
                    key = content_key(job)
                    if link in seen_links or key in seen_content:
                        continue
                    seen_links.add(link)
                    seen_content.add(key)
                    items.append(item)

                if len(results) < RESULTS_PER_PAGE:
                    del next_page[state]
                else:
                    next_page[state] = page + 1

        print(f"Adzuna: {len(items)} vagas em {calls} chamadas.")
        return items

    def _publishable(self, item: dict):
        try:
            job = normalize_job(self.parse(item))
        except ValueError:  # sem título ou sem link
            return None
        return None if validate_job(job) else job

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
            category=(
                AREAS.get((item.get("category") or {}).get("tag"))
                or area_from_title(item.get("title"))
            ),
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
    adapter = AdzunaAdapter()
    items = adapter.discover()

    for item in items:
        job = normalize_job(adapter.parse(adapter.fetch(item)))
        print(
            f"{job.title} | {job.company!r} | {job.city} / {job.state} | "
            f"{job.category} | {job.published_at}"
        )

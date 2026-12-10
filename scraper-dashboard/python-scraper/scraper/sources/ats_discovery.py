from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

import httpx
import pymysql

from scraper.errors import describe_error, is_transient
from scraper.enrichment.gemini_client import GeminiStructuredOutputError
from scraper.enrichment.llm_extractor import extract_job_from_html
from scraper.fetching.http_client import (
    FetchSkippedError,
    fetch_html,
    hash_url,
)
from scraper.fetching.serper_client import SerperSearchError, search_serper
from scraper.models.job import RawJob
from scraper.render.fallback import render_if_needed
from scraper.settings import get_api_key
from scraper.sources.base import JobSourceAdapter
from scraper.storage.mysql_store import (
    get_approved_signatures,
    get_blocked_url_hashes,
    get_existing_job_url_hashes,
    upsert_url_status,
)

DORK_QUERIES = (
    "site:inhire.app vagas tecnologia Brasil",
    "site:solides.jobs vagas tecnologia",
    "site:jobs.lever.co remote Brazil software",
    "site:jobs.ashbyhq.com Brazil OR remote software",
    "site:job-boards.greenhouse.io Brazil OR remote engineering",
)

ALLOWED_DISCOVERY_DOMAINS = (
    "inhire.app",
    "solides.jobs",
    "lever.co",
    "ashbyhq.com",
    "greenhouse.io",
)


def is_supported_discovery_url(url: str) -> bool:
    """HTTPS e host dentro de ALLOWED_DISCOVERY_DOMAINS."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    hostname = (parts.hostname or "").lower()
    return bool(
        parts.scheme == "https"
        and hostname
        and any(
            hostname == domain or hostname.endswith("." + domain)
            for domain in ALLOWED_DISCOVERY_DOMAINS
        )
    )


class AtsDiscoveryError(RuntimeError):
    pass


class AtsDiscoveryAdapter(JobSourceAdapter):
    source_slug = "ats_discovery"

    def __init__(self) -> None:
        self.blocked_hashes: set[str] = set()
        self.existing_url_hashes: set[str] = set()
        self.approved_signatures: list[dict[str, object]] = []
        self.domain_failures: dict[str, int] = {}
        self.metrics = {
            "urls_discovered": 0,
            "skipped_by_cache": 0,
            "sent_to_quarantine": 0,
            "extracted_via_ai": 0,
            "rendered_via_browser": 0,
        }
        self.renderer = None  # só os testes trocam; padrão: fila do worker de renderização

    @staticmethod
    def query_for_day(day: datetime | None = None) -> str:
        current_day = day or datetime.now(timezone.utc)
        return DORK_QUERIES[current_day.date().toordinal() % len(DORK_QUERIES)]

    @staticmethod
    def _is_supported_url(url: str) -> bool:
        return is_supported_discovery_url(url)

    def _load_database_filters(self) -> None:
        lookups = (
            ("URL cache", get_blocked_url_hashes, "blocked_hashes"),
            ("existing job URLs", get_existing_job_url_hashes, "existing_url_hashes"),
            ("approved signatures", get_approved_signatures, "approved_signatures"),
        )
        for label, lookup, attribute in lookups:
            try:
                setattr(self, attribute, lookup())
            except pymysql.MySQLError as err:
                print(f"Warning: {label} unavailable for ATS discovery: {err}")
                if is_transient(err):
                    self.record_transient_error(f"ats_discovery {label}: {describe_error(err)}")

    def discover(self) -> list[dict]:
        missing_keys = [
            name
            for name in ("SERPER_API_KEY", "GEMINI_API_KEY")
            if not get_api_key(name)
        ]
        if missing_keys:
            print(
                "Warning: ATS discovery disabled; configure "
                + ", ".join(missing_keys)
                + "."
            )
            return []

        self._load_database_filters()
        try:
            results = search_serper(self.query_for_day(), num=10)
        except (SerperSearchError, ValueError) as err:
            print(f"Warning: ATS discovery search failed: {err}")
            if is_transient(err):
                self.record_transient_error(f"ats_discovery busca: {describe_error(err)}")
            return []

        self.metrics["urls_discovered"] += len(results)
        candidates = []
        seen_hashes: set[str] = set()
        for result in results:
            url = result.get("link", "")
            if not self._is_supported_url(url):
                continue
            url_hash = hash_url(url)
            if (
                url_hash in self.blocked_hashes
                or url_hash in self.existing_url_hashes
                or url_hash in seen_hashes
            ):
                self.metrics["skipped_by_cache"] += 1
                continue
            seen_hashes.add(url_hash)
            candidates.append({"url": url})
        return candidates

    def _mark_dead(self, url: str, http_code: int) -> None:
        self.blocked_hashes.add(hash_url(url))
        try:
            upsert_url_status(url, "dead", http_code)
        except pymysql.MySQLError as err:
            print(f"Warning: unable to cache rejected discovery URL: {err}")

    def fetch(self, item: dict) -> dict:
        url = item.get("url", "")
        try:
            final_url, page = fetch_html(
                url,
                blocked_hashes=self.blocked_hashes,
                approved_signatures=self.approved_signatures,
                domain_failures=self.domain_failures,
            )
        except FetchSkippedError as err:
            self.metrics["skipped_by_cache"] += 1
            if err.reason == "soft_404_learned_signature":
                self._mark_dead(url, 200)
            raise AtsDiscoveryError(
                f"URL skipped by cache or learned signature ({err.reason})."
            ) from err
        except httpx.HTTPStatusError as err:
            status_code = err.response.status_code
            if status_code in {404, 410}:
                self._mark_dead(url, status_code)
            elif is_transient(err):
                self.record_transient_error(f"ats_discovery página: {describe_error(err)}")
            raise AtsDiscoveryError(
                f"Could not fetch discovery URL (HTTP {status_code})."
            ) from err
        except httpx.RequestError as err:
            if is_transient(err):
                self.record_transient_error(f"ats_discovery página: {describe_error(err)}")
            raise AtsDiscoveryError("Could not fetch discovery URL due to a network error.") from err

        if not self._is_supported_url(final_url):
            raise AtsDiscoveryError("Discovery URL redirected outside the supported ATS hosts.")
        # Reserva: só se o httpx não trouxe o conteúdo e o domínio exige JavaScript
        page, rendered = render_if_needed(final_url, page, renderer=self.renderer)
        if rendered:
            self.metrics["rendered_via_browser"] += 1
        return {"url": url, "html": page}

    def parse(self, item: dict) -> RawJob:
        url = item.get("url", "")
        try:
            job = extract_job_from_html(url, item.get("html", ""))
        except (GeminiStructuredOutputError, ValueError) as err:
            if is_transient(err):  # Gemini: timeout, 429 ou 5xx
                self.record_transient_error(f"ats_discovery IA: {describe_error(err.__cause__ or err)}")
            raise AtsDiscoveryError(f"AI extraction failed: {err}") from err

        self.metrics["extracted_via_ai"] += 1
        if job is None:
            raise AtsDiscoveryError("The page was rejected as an expired or invalid job.")

        return job

    def record_quarantine(self) -> None:
        self.metrics["sent_to_quarantine"] += 1

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        job_id = raw_job.get("external_id") or raw_job.get("id")
        return str(job_id) if job_id is not None else None


def _run_isolated(limit: int) -> int:
    """`python -m scraper.sources.ats_discovery [--limit N]`: testa o adaptador sozinho.

    Usa as chaves reais (Serper e Gemini consomem cota), mas não grava nada: só
    imprime as URLs descobertas e as vagas extraídas.
    """
    adapter = AtsDiscoveryAdapter()
    items = adapter.discover()[:limit]
    print(f"{len(items)} URL(s) para analisar (limite {limit}).")
    for item in items:
        try:
            job = adapter.parse(adapter.fetch(item))
        except Exception as err:  # uma página ruim não interrompe o teste
            print(f"- {item.get('url')}: ignorada ({describe_error(err)})")
            continue
        print(f"- {job.title} | {job.company} | {job.source_url}")
    print(f"Métricas: {adapter.metrics}")
    if adapter.transient_errors:
        print(f"Falhas transitórias: {adapter.transient_errors}")
    return 0


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Testa o ATS discovery sem gravar nada.")
    parser.add_argument("--limit", type=int, default=5)
    raise SystemExit(_run_isolated(parser.parse_args().limit))

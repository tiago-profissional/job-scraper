"""Processamento de uma fonte, compartilhado pelo main.py e pelo worker do painel."""
from dataclasses import dataclass, field

import httpx
import pymysql
from pydantic import ValidationError

from scraper.errors import describe_error, is_transient

from scraper.models.job import NormalizedJob
from scraper.normalization.job_normalizer import normalize_job
from scraper.sources.adzuna import AdzunaAdapter
from scraper.sources.arbeitnow import ArbeitnowAdapter
from scraper.sources.ashby import AshbyAdapter
from scraper.sources.ats_discovery import AtsDiscoveryAdapter, AtsDiscoveryError
from scraper.sources.breezy import BreezyAdapter
from scraper.sources.github_vagas import GithubVagasAdapter
from scraper.sources.greenhouse import GreenhouseAdapter
from scraper.sources.himalayas import HimalayasAdapter
from scraper.sources.jobicy import JobicyAdapter
from scraper.sources.jooble import JoobleAdapter
from scraper.sources.lever import LeverAdapter
from scraper.sources.loopcv import LoopCVAdapter
from scraper.sources.quickin import QuickinAdapter
from scraper.sources.remoteok import RemoteOkAdapter
from scraper.sources.remotive import RemotiveAdapter
from scraper.sources.serpapi import SerpApiAdapter
from scraper.sources.smartrecruiters import SmartRecruitersAdapter
from scraper.sources.theirstack import TheirStackAdapter
from scraper.sources.weworkremotely import WeWorkRemotelyAdapter
from scraper.sources.workable import WorkableAdapter
from scraper.storage.json_store import RAW_JOBS_PATH, StorageError, persist_raw
from scraper.fetching.http_client import hash_url
from scraper.quality import PUBLISH, REJECT, REVIEW, score_job
from scraper.storage.mysql_store import (
    enqueue_quality_review,
    get_approved_signatures,
    get_blocked_url_hashes,
    get_recently_verified_url_hashes,
)
from scraper.validation.job_validator import validate_job

# A ordem é a de execução do main.py
ADAPTER_CLASSES = (
    AdzunaAdapter,
    RemotiveAdapter,
    ArbeitnowAdapter,
    GreenhouseAdapter,
    AshbyAdapter,
    LeverAdapter,
    SmartRecruitersAdapter,
    WorkableAdapter,
    BreezyAdapter,
    AtsDiscoveryAdapter,
    JoobleAdapter,
    SerpApiAdapter,
    LoopCVAdapter,
    TheirStackAdapter,
    GithubVagasAdapter,
    JobicyAdapter,
    RemoteOkAdapter,
    HimalayasAdapter,
    WeWorkRemotelyAdapter,
    QuickinAdapter,
)


def build_adapters() -> list:
    return [adapter_class() for adapter_class in ADAPTER_CLASSES]


@dataclass
class UrlFilters:
    blocked_hashes: set[str] = field(default_factory=set)
    approved_signatures: list[dict[str, object]] = field(default_factory=list)
    domain_failures: dict[str, int] = field(default_factory=dict)
    # Vagas já publicadas com link checado há pouco: pulam a checagem de disponibilidade
    recently_verified: set[str] = field(default_factory=set)
    # URLs que nesta rodada não foram checadas (o cache delas não é renovado ao gravar)
    unverified_urls: set[str] = field(default_factory=set)


def load_url_filters() -> UrlFilters:
    try:
        return UrlFilters(
            blocked_hashes=get_blocked_url_hashes(include_processed=False),
            approved_signatures=get_approved_signatures(),
            recently_verified=get_recently_verified_url_hashes(),
        )
    except pymysql.MySQLError:
        print("URL cache unavailable; continuing without cached blocks or signatures.")
        return UrlFilters()


@dataclass
class SourceResult:
    found: int = 0
    valid_jobs: list[NormalizedJob] = field(default_factory=list)
    # Falhas de rede, timeout, 429 ou 5xx: a coleta pode estar incompleta e vale repetir
    transient_errors: list[str] = field(default_factory=list)
    sent_to_review: int = 0   # score de qualidade de 50 a 74
    rejected_quality: int = 0  # score abaixo de 50

    @property
    def invalid(self) -> int:
        return self.found - len(self.valid_jobs)


def process_source(adapter, filters: UrlFilters, now, *, raw_path=RAW_JOBS_PATH) -> SourceResult:
    """Coleta, normaliza e valida uma fonte e grava o JSON bruto dela."""
    print(f"\n--- Running adapter: {adapter.source_slug} ---")
    getattr(adapter, "transient_errors", []).clear()  # falhas de execuções anteriores não valem
    items = adapter.discover()
    print(f"Jobs found in {adapter.source_slug}: {len(items)}")

    valid_jobs: list[NormalizedJob] = []
    valid_raw_items: list[dict] = []
    sent_to_review = rejected_quality = 0
    is_discovery = isinstance(adapter, AtsDiscoveryAdapter)

    for item in items:
        try:
            fetched_item = adapter.fetch(item)
            raw_job = adapter.parse(fetched_item)
        except AtsDiscoveryError as err:
            print(f"ATS discovery skipped '{item.get('url', '')}': {err}")
            continue
        except ValidationError as err:  # vaga sem título ou com link inválido
            fields = sorted({str(error["loc"][0]) for error in err.errors() if error["loc"]})
            print(f"{adapter.source_slug}: item ignorado (campo inválido: {', '.join(fields)}).")
            continue
        except httpx.HTTPError as err:  # uma vaga com erro de rede não derruba a fonte
            print(f"{adapter.source_slug}: item ignorado ({describe_error(err)}).")
            if is_transient(err):
                adapter.record_transient_error(f"{adapter.source_slug} item: {describe_error(err)}")
            continue

        normalized = normalize_job(raw_job)
        quarantine_text = fetched_item.get("html", "") if is_discovery else None
        source_url = str(normalized.source_url)
        link_is_fresh = hash_url(source_url) in filters.recently_verified
        reasons = validate_job(
            normalized,
            blocked_hashes=filters.blocked_hashes,
            approved_signatures=filters.approved_signatures,
            domain_failures=filters.domain_failures,
            quarantine_text=quarantine_text,
            skip_link_check=link_is_fresh,
        )

        if not reasons:
            quality = score_job(normalized)
            if quality.decision == REJECT:
                print(f"Low quality job '{normalized.title}' rejected: {quality.summary()}")
                rejected_quality += 1
                continue
            if quality.decision == REVIEW:
                if enqueue_quality_review(normalized, quality.score, quality.summary()):
                    print(f"Job '{normalized.title}' sent to review: {quality.summary()}")
                    sent_to_review += 1
                    continue
                print("Quality review unavailable (migration 004 missing); publishing the job.")
            if link_is_fresh:
                filters.unverified_urls.add(source_url)
            valid_jobs.append(normalized)
            if is_discovery:
                valid_raw_items.append(raw_job.model_dump(mode="json"))
            else:
                valid_raw_items.append(fetched_item)
        else:
            print(f"Invalid job '{normalized.title}' rejected: {', '.join(reasons)}")
            if is_discovery and any(
                reason in {"soft_404_no_job_signals", "soft_404_thin_or_empty_page"}
                for reason in reasons
            ):
                adapter.record_quarantine()

    print(f"Valid: {len(valid_jobs)} | Invalid in source: {len(items) - len(valid_jobs)}")

    try:
        raw_res = persist_raw(
            raw_path, adapter.source_slug, valid_raw_items, seen_at=now,
            external_id_of=adapter.source_external_id,
        )
        print(f"raw ({adapter.source_slug}): added {raw_res['added']} / unchanged {raw_res['unchanged']}")
    except StorageError as err:
        print(f"Storage error (raw): {err}")

    return SourceResult(
        found=len(items),
        valid_jobs=valid_jobs,
        transient_errors=list(getattr(adapter, "transient_errors", [])),
        sent_to_review=sent_to_review,
        rejected_quality=rejected_quality,
    )

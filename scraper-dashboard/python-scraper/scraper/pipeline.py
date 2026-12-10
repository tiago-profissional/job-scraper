"""Processamento de uma fonte, compartilhado pelo main.py e pelo worker do painel."""
from dataclasses import dataclass, field

import pymysql

from scraper.models.job import NormalizedJob
from scraper.normalization.job_normalizer import normalize_job
from scraper.sources.adzuna import AdzunaAdapter
from scraper.sources.arbeitnow import ArbeitnowAdapter
from scraper.sources.ashby import AshbyAdapter
from scraper.sources.ats_discovery import AtsDiscoveryAdapter, AtsDiscoveryError
from scraper.sources.breezy import BreezyAdapter
from scraper.sources.greenhouse import GreenhouseAdapter
from scraper.sources.jooble import JoobleAdapter
from scraper.sources.lever import LeverAdapter
from scraper.sources.loopcv import LoopCVAdapter
from scraper.sources.remotive import RemotiveAdapter
from scraper.sources.serpapi import SerpApiAdapter
from scraper.sources.smartrecruiters import SmartRecruitersAdapter
from scraper.sources.theirstack import TheirStackAdapter
from scraper.sources.workable import WorkableAdapter
from scraper.storage.json_store import RAW_JOBS_PATH, StorageError, persist_raw
from scraper.storage.mysql_store import get_approved_signatures, get_blocked_url_hashes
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
)


def build_adapters() -> list:
    return [adapter_class() for adapter_class in ADAPTER_CLASSES]


@dataclass
class UrlFilters:
    blocked_hashes: set[str] = field(default_factory=set)
    approved_signatures: list[dict[str, object]] = field(default_factory=list)
    domain_failures: dict[str, int] = field(default_factory=dict)


def load_url_filters() -> UrlFilters:
    try:
        return UrlFilters(
            blocked_hashes=get_blocked_url_hashes(),
            approved_signatures=get_approved_signatures(),
        )
    except pymysql.MySQLError:
        print("URL cache unavailable; continuing without cached blocks or signatures.")
        return UrlFilters()


@dataclass
class SourceResult:
    found: int = 0
    valid_jobs: list[NormalizedJob] = field(default_factory=list)

    @property
    def invalid(self) -> int:
        return self.found - len(self.valid_jobs)


def process_source(adapter, filters: UrlFilters, now, *, raw_path=RAW_JOBS_PATH) -> SourceResult:
    """Coleta, normaliza e valida uma fonte e grava o JSON bruto dela."""
    print(f"\n--- Running adapter: {adapter.source_slug} ---")
    items = adapter.discover()
    print(f"Jobs found in {adapter.source_slug}: {len(items)}")

    valid_jobs: list[NormalizedJob] = []
    valid_raw_items: list[dict] = []
    is_discovery = isinstance(adapter, AtsDiscoveryAdapter)

    for item in items:
        try:
            fetched_item = adapter.fetch(item)
            raw_job = adapter.parse(fetched_item)
        except AtsDiscoveryError as err:
            print(f"ATS discovery skipped '{item.get('url', '')}': {err}")
            continue

        normalized = normalize_job(raw_job)
        quarantine_text = fetched_item.get("html", "") if is_discovery else None
        reasons = validate_job(
            normalized,
            blocked_hashes=filters.blocked_hashes,
            approved_signatures=filters.approved_signatures,
            domain_failures=filters.domain_failures,
            quarantine_text=quarantine_text,
        )

        if not reasons:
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

    return SourceResult(found=len(items), valid_jobs=valid_jobs)

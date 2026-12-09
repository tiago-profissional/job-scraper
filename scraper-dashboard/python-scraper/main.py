import sys

import pymysql

from scraper.models.job import NormalizedJob
from scraper.normalization.job_normalizer import normalize_job
from scraper.sources.ashby import AshbyAdapter
from scraper.sources.adzuna import AdzunaAdapter
from scraper.sources.arbeitnow import ArbeitnowAdapter
from scraper.sources.ats_discovery import AtsDiscoveryAdapter, AtsDiscoveryError
from scraper.sources.greenhouse import GreenhouseAdapter
from scraper.sources.jooble import JoobleAdapter
from scraper.sources.lever import LeverAdapter
from scraper.sources.loopcv import LoopCVAdapter
from scraper.sources.remotive import RemotiveAdapter
from scraper.sources.serpapi import SerpApiAdapter
from scraper.sources.smartrecruiters import SmartRecruitersAdapter
from scraper.sources.theirstack import TheirStackAdapter
from scraper.sources.workable import WorkableAdapter
from scraper.sources.breezy import BreezyAdapter
from scraper.storage.json_store import (
    PROCESSED_JOBS_PATH,
    RAW_JOBS_PATH,
    StorageError,
    persist_jobs,
    persist_raw,
    utc_now,
)
from scraper.storage.mysql_store import (
    get_approved_signatures,
    get_blocked_url_hashes,
    persist_jobs_to_mysql,
)
from scraper.validation.job_validator import validate_job
from scraper.verification.verify_jobs import verify_jobs


def main() -> int:
    adapters = [
        AdzunaAdapter(),
        RemotiveAdapter(),
        ArbeitnowAdapter(),
        GreenhouseAdapter(),
        AshbyAdapter(),
        LeverAdapter(),
        SmartRecruitersAdapter(),
        WorkableAdapter(),
        BreezyAdapter(),
        AtsDiscoveryAdapter(),
        JoobleAdapter(),
        SerpApiAdapter(),
        LoopCVAdapter(),
        TheirStackAdapter(),
    ]

    total_valid_jobs: list[NormalizedJob] = []
    now = utc_now()
    try:
        blocked_hashes = get_blocked_url_hashes()
        approved_signatures = get_approved_signatures()
    except pymysql.MySQLError:
        print("URL cache unavailable; continuing without cached blocks or signatures.")
        blocked_hashes = set()
        approved_signatures = []
    domain_failures: dict[str, int] = {}

    for adapter in adapters:
        print(f"\n--- Running adapter: {adapter.source_slug} ---")
        items = adapter.discover()
        print(f"Jobs found in {adapter.source_slug}: {len(items)}")

        valid_jobs: list[NormalizedJob] = []
        valid_raw_items: list[dict] = []

        for item in items:
            try:
                fetched_item = adapter.fetch(item)
                raw_job = adapter.parse(fetched_item)
            except AtsDiscoveryError as err:
                print(f"ATS discovery skipped '{item.get('url', '')}': {err}")
                continue

            normalized = normalize_job(raw_job)
            quarantine_text = (
                fetched_item.get("html", "")
                if isinstance(adapter, AtsDiscoveryAdapter)
                else None
            )
            reasons = validate_job(
                normalized,
                blocked_hashes=blocked_hashes,
                approved_signatures=approved_signatures,
                domain_failures=domain_failures,
                quarantine_text=quarantine_text,
            )

            if not reasons:
                valid_jobs.append(normalized)
                if isinstance(adapter, AtsDiscoveryAdapter):
                    valid_raw_items.append(raw_job.model_dump(mode="json"))
                else:
                    valid_raw_items.append(fetched_item)
            else:
                print(f"Invalid job '{normalized.title}' rejected: {', '.join(reasons)}")
                if (
                    isinstance(adapter, AtsDiscoveryAdapter)
                    and any(
                        reason
                        in {"soft_404_no_job_signals", "soft_404_thin_or_empty_page"}
                        for reason in reasons
                    )
                ):
                    adapter.record_quarantine()

        print(f"Valid: {len(valid_jobs)} | Invalid in source: {len(items) - len(valid_jobs)}")
        total_valid_jobs.extend(valid_jobs)

        try:
            raw_res = persist_raw(
                RAW_JOBS_PATH,
                adapter.source_slug,
                valid_raw_items,
                seen_at=now,
            )
            print(f"raw ({adapter.source_slug}): added {raw_res['added']} / unchanged {raw_res['unchanged']}")
        except StorageError as err:
            print(f"Storage error (raw): {err}")

    try:
        proc_res = persist_jobs(
            PROCESSED_JOBS_PATH,
            total_valid_jobs,
            NormalizedJob,
            seen_at=now,
        )
        print(f"\n--- Total Processed Storage Summary ---")
        print(f"processed: added {proc_res['added']} / unchanged {proc_res['unchanged']}")
    except StorageError as err:
        print(f"Storage error (processed): {err}")

    discovery = next(
        adapter for adapter in adapters if isinstance(adapter, AtsDiscoveryAdapter)
    )
    print("\n--- Fase 2 Discovery Metrics ---")
    print(f"URLs descobertas: {discovery.metrics['urls_discovered']}")
    print(f"Puladas pelo cache: {discovery.metrics['skipped_by_cache']}")
    print(f"Enviadas para quarentena: {discovery.metrics['sent_to_quarantine']}")
    print(f"Extraídas via IA: {discovery.metrics['extracted_via_ai']}")

    # Sincroniza vagas válidas e remove vagas expiradas do MySQL
    persist_jobs_to_mysql(total_valid_jobs)
    try:
        return verify_jobs()  # 1 quando a trava dispara
    except pymysql.MySQLError as err:
        print(f"Erro durante a limpeza de vagas no MySQL: {err}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
import sys

import pymysql

from scraper.models.job import NormalizedJob
from scraper.pipeline import build_adapters, load_url_filters, process_source
from scraper.sources.ats_discovery import AtsDiscoveryAdapter
from scraper.storage.json_store import (
    PROCESSED_JOBS_PATH,
    StorageError,
    persist_jobs,
    utc_now,
)
from scraper.storage.mysql_store import (
    get_disabled_source_slugs,
    persist_jobs_to_mysql,
)
from scraper.verification.verify_jobs import verify_jobs


def main() -> int:
    adapters = build_adapters()
    # Fontes desligadas no painel; sem as tabelas da Fase 3, todas rodam
    disabled = get_disabled_source_slugs()
    if disabled:
        print(f"Fontes desligadas no painel: {', '.join(sorted(disabled))}")

    total_valid_jobs: list[NormalizedJob] = []
    now = utc_now()
    filters = load_url_filters()

    for adapter in adapters:
        if adapter.source_slug in disabled:
            continue
        result = process_source(adapter, filters, now)
        total_valid_jobs.extend(result.valid_jobs)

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

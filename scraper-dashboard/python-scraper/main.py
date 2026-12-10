import sys

import pymysql

from scraper.models.job import NormalizedJob
from scraper.panel.security import safe_error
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

    failures: dict[str, str] = {}
    for adapter in adapters:
        if adapter.source_slug in disabled:
            continue
        try:
            result = process_source(adapter, filters, now)
        except Exception as err:  # uma fonte com erro não pode derrubar as outras
            failures[adapter.source_slug] = safe_error(err)
            print(f"Fonte {adapter.source_slug} falhou: {failures[adapter.source_slug]}")
            continue
        total_valid_jobs.extend(result.valid_jobs)
        if result.sent_to_review or result.rejected_quality:
            print(
                f"{adapter.source_slug}: qualidade -> {result.sent_to_review} em revisão, "
                f"{result.rejected_quality} rejeitada(s)."
            )
        if result.transient_errors:
            failures[adapter.source_slug] = (
                f"{len(result.transient_errors)} falha(s) transitória(s): "
                + "; ".join(result.transient_errors[:3])
            )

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

    if failures:
        print("\n--- Fontes com falha (as demais seguiram) ---")
        for slug, reason in failures.items():
            print(f"{slug}: {reason}")

    # Sincroniza vagas válidas e remove vagas expiradas do MySQL
    persist_jobs_to_mysql(total_valid_jobs, unverified_urls=filters.unverified_urls)
    try:
        return verify_jobs()  # 1 quando a trava dispara
    except pymysql.MySQLError as err:
        print(f"Erro durante a limpeza de vagas no MySQL: {err}")
        return 0


if __name__ == "__main__":
    sys.exit(main())

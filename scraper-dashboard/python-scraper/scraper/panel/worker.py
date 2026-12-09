"""Worker do painel: executa os pedidos da fila `scraper_runs`, um de cada vez.

    python -m scraper.panel.worker [--once]

Só um worker roda por banco (trava GET_LOCK do MySQL). Sem isso, um segundo
worker marcaria como falha a execução do primeiro ao recuperar as "interrompidas".
"""
import argparse
import sys
import time

import pymysql

from scraper import pipeline
from scraper.models.job import NormalizedJob
from scraper.panel import store
from scraper.panel.approval import ApprovalError, approve_quarantine_item
from scraper.panel.security import database_banner, safe_error
from scraper.storage.json_store import (
    PROCESSED_JOBS_PATH,
    RAW_JOBS_PATH,
    StorageError,
    persist_jobs,
    utc_now,
)
from scraper.storage.mysql_store import persist_jobs_to_mysql

POLL_SECONDS = 5


def _run_source(run: dict, raw_path, processed_path) -> dict[str, int]:
    slug = run["source"]
    adapter = next((a for a in pipeline.build_adapters() if a.source_slug == slug), None)
    if adapter is None:
        raise RuntimeError(f"Fonte desconhecida: {slug}")
    if store.is_source_enabled(slug) is False:
        raise RuntimeError("A fonte foi desligada antes da execução.")

    now = utc_now()
    result = pipeline.process_source(
        adapter, pipeline.load_url_filters(), now, raw_path=raw_path
    )
    try:
        persist_jobs(processed_path, result.valid_jobs, NormalizedJob, seen_at=now)
    except StorageError as err:
        print(f"Storage error (processed): {err}")
    saved = persist_jobs_to_mysql(result.valid_jobs, raise_on_error=True)
    return {
        "found": result.found,
        "valid": len(result.valid_jobs),
        "invalid": result.invalid,
        "saved": saved,
    }


def execute_run(run: dict, *, client=None, gemini_client=None,
                raw_path=RAW_JOBS_PATH, processed_path=PROCESSED_JOBS_PATH) -> None:
    label = f"#{run['id']} ({run['kind']}: {run['source'] or run['target_id']})"
    print(f"Execução {label} iniciada.")
    try:
        if run["kind"] == "approve":
            item = store.get_quarantine_item(run["target_id"])
            if item is None:
                raise ApprovalError("O item da quarentena não existe mais.")
            if item["status"] not in store.STAGING_STATUSES:
                raise ApprovalError(f"O item já foi resolvido ({item['status']}).")
            counts = approve_quarantine_item(
                item, client=client, gemini_client=gemini_client,
                raw_path=raw_path, processed_path=processed_path,
            )
        else:
            counts = _run_source(run, raw_path, processed_path)
    except ApprovalError as err:
        store.finish_run(run["id"], error=str(err))
        print(f"Execução {label} falhou: {err}")
        return
    except Exception as err:  # a falha fica registrada na execução, o worker segue
        error = safe_error(err)
        store.finish_run(run["id"], error=error)
        print(f"Execução {label} falhou: {error}")
        return
    store.finish_run(run["id"], **counts)
    print(f"Execução {label} concluída: {counts}")


def run_worker(*, once: bool = False, poll_seconds: float = POLL_SECONDS,
               sleep=time.sleep, **options) -> int:
    print(f"Worker do painel | {database_banner()}", flush=True)
    lock = store.acquire_worker_lock()
    if lock is None:
        print("Já existe um worker rodando neste banco; este não vai executar nada.")
        return 1
    try:
        stale = store.recover_stale_runs()
        if stale:
            print(f"{stale} execução(ões) interrompida(s) marcada(s) como falha.")
        while True:
            if not store.lock_is_held(lock):
                print("A trava do worker foi perdida; encerrando.")
                return 1
            run = store.claim_next_run()
            if run is not None:
                execute_run(run, **options)
                continue
            if once:
                return 0
            sleep(poll_seconds)
    finally:
        lock.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Worker do painel de controle.")
    parser.add_argument("--once", action="store_true", help="esvazia a fila e sai")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        return run_worker(once=args.once)
    except pymysql.MySQLError as err:
        print(f"Banco indisponível ({type(err).__name__}); verifique as tabelas da migration 002.")
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())

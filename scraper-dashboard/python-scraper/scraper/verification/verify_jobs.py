"""Verificação periódica das vagas salvas. Não coleta e não usa a API da Adzuna.

    python -m scraper.verification.verify_jobs [--simular] [--ignorar-trava]

Fontes que não são a Adzuna: a vaga só sai quando o link confirma (HTTP 404, 410
ou aviso de vaga encerrada). Erro de rede, bloqueio e página ambígua mantêm a
vaga. A Adzuna não tem os links testados: sai somente por idade. As fontes de API
ou RSS (FEED_SOURCE_MAX_STALE_DAYS) também não: a vaga sai quando a coleta deixa
de reencontrá-la.

A trava suspende apenas a remoção por link. O main.py usa estas mesmas regras.
"""
import argparse
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.parse import urlsplit

import httpx

from scraper.fetching.http_client import (
    DEFAULT_HEADERS,
    _extract_title,
    _extract_visible_text,
)
from scraper.fetching.github_client import github_headers
from scraper.fetching.job_scope import (
    FEED_SOURCE_MAX_STALE_DAYS,
    MAX_JOB_AGE_DAYS,
    SILENT_COMPANY_MAX_DAYS,
)
from scraper.storage.mysql_store import get_db_connection

MAX_REMOVAL_PERCENT = 20
MIN_DEAD_FOR_BRAKE = 5  # com poucas vagas, uma só já passaria do percentual
GONE_STATUS_CODES = {404, 410}
MAX_WORKERS = 5

# Somente avisos explícitos de encerramento. A lista da coleta é mais ampla
# (inclui "page not found" e marcas de SPA) e não serve para apagar vaga salva.
CLOSED_PHRASES = (
    "vaga encerrada",
    "vaga expirada",
    "vaga indisponível",
    "esta vaga não está mais disponível",
    "processo seletivo encerrado",
    "candidaturas encerradas",
    "this job is no longer available",
    "job is no longer available",
    "job you are looking for is no longer open",
    "this position has been filled",
    "job has expired",
    "no longer accepting applications",
    "sorry, this job is closed",
)

AGE_CONDITION = (
    "source = 'adzuna' AND COALESCE(published_at, fetched_at) < "
    "DATE_SUB(UTC_TIMESTAMP(), INTERVAL %s DAY)"
)


_FEED_SOURCES = ", ".join(f"'{source}'" for source in FEED_SOURCE_MAX_STALE_DAYS)
_STALE_DAYS = " ".join(
    f"WHEN '{source}' THEN {days}" for source, days in FEED_SOURCE_MAX_STALE_DAYS.items()
)
# "https://jobs.quickin.io/<empresa>/jobs/<id>" -> o trecho até a empresa
_BOARD_URL = (
    "IF({t}.source = 'quickin', SUBSTRING_INDEX(COALESCE({t}.source_url, ''), '/jobs/', 1), '')"
)
# O prazo conta da última coleta da própria fonte (no Quickin, da própria empresa), não
# de hoje: se a API ficar fora do ar ou a coleta parar, nenhuma vaga é apagada por isso.
GONE_FROM_FEED = (
    "FROM jobs AS j JOIN ("
    f"SELECT s.source, {_BOARD_URL.format(t='s')} AS board_url, MAX(s.fetched_at) AS last_seen "
    f"FROM jobs AS s WHERE s.source IN ({_FEED_SOURCES}) GROUP BY s.source, board_url"
    f") AS latest ON latest.source = j.source AND latest.board_url = {_BOARD_URL.format(t='j')} "
    "JOIN ("
    "SELECT source, MAX(fetched_at) AS last_seen FROM jobs "
    f"WHERE source IN ({_FEED_SOURCES}) GROUP BY source"
    ") AS latest_source ON latest_source.source = j.source "
    "WHERE j.fetched_at < DATE_SUB(latest.last_seen, "
    f"INTERVAL CASE j.source {_STALE_DAYS} END DAY) "
    "OR j.fetched_at < DATE_SUB(latest_source.last_seen, "
    f"INTERVAL {SILENT_COMPANY_MAX_DAYS} DAY)"
)


def _plain_text(value: str) -> str:
    return re.sub(r"\s+", " ", unescape(value)).strip().lower()


def _check_github_issue(url: str) -> str | None:
    match = re.fullmatch(r"/([^/]+)/([^/]+)/issues/(\d+)/?", urlsplit(url).path)
    owner, repo, number = match.groups()
    response = httpx.get(
        f"https://api.github.com/repos/{owner}/{repo}/issues/{number}",
        timeout=8.0,
        headers=github_headers(),
    )
    if response.status_code in GONE_STATUS_CODES:
        return f"http_{response.status_code}"
    if response.status_code == 200 and response.json().get("state") == "closed":
        return "vaga_encerrada"
    return None


def _check_page(url: str, description: str) -> str | None:
    response = httpx.get(url, timeout=8.0, headers=DEFAULT_HEADERS, follow_redirects=True)
    if response.status_code in GONE_STATUS_CODES:
        return f"http_{response.status_code}"
    if response.status_code != 200:
        return None

    # Só título e texto visível: scripts trazem mensagens de erro em toda página.
    page = _plain_text(
        f"{_extract_title(response.text)} {_extract_visible_text(response.text)}"
    )
    own_text = _plain_text(description)
    for phrase in CLOSED_PHRASES:
        # Frase que já fazia parte do anúncio não é aviso de encerramento
        if phrase in page and phrase not in own_text:
            return "vaga_encerrada"
    return None


def check_link(url: str, description: str = "") -> str | None:
    """Motivo para remover, ou None quando o link não confirma que a vaga saiu."""
    try:
        parts = urlsplit(url)
        if parts.hostname == "github.com" and re.fullmatch(
            r"/[^/]+/[^/]+/issues/\d+/?", parts.path
        ):
            return _check_github_issue(url)
        return _check_page(url, description)
    except Exception as err:  # rede, URL malformada etc. não provam nada
        print(f"  sem resposta ({type(err).__name__}), vaga mantida: {url}")
        return None


def _job_links(row: tuple) -> list[str]:
    _, _, _, source_url, apply_url, _ = row
    return [
        url
        for url in dict.fromkeys((source_url, apply_url))
        if url and url.lower().startswith(("http://", "https://"))
    ]


def _check_job(row: tuple) -> str | None:
    description = row[5] or ""
    for url in _job_links(row):
        reason = check_link(url, description)
        if reason:
            return reason
    return None


def _load_jobs() -> tuple[list[tuple], int, int]:
    """Vagas a testar por link, quantas da Adzuna passaram da idade e quantas saíram da API/RSS."""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, title, source, source_url, apply_url, description "
                f"FROM jobs WHERE source <> 'adzuna' AND source NOT IN ({_FEED_SOURCES})"
            )
            rows = [row for row in cursor.fetchall() if _job_links(row)]
            cursor.execute(
                f"SELECT COUNT(*) FROM jobs WHERE {AGE_CONDITION}", (MAX_JOB_AGE_DAYS,)
            )
            old_adzuna = cursor.fetchone()[0]
            cursor.execute(f"SELECT COUNT(*) {GONE_FROM_FEED}")
            gone_from_feed = cursor.fetchone()[0]
    finally:
        connection.close()
    return rows, old_adzuna, gone_from_feed


def _delete_jobs(dead_ids: list[int]) -> tuple[int, int, int]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            removed_by_link = 0
            if dead_ids:
                placeholders = ", ".join(["%s"] * len(dead_ids))
                cursor.execute(f"DELETE FROM jobs WHERE id IN ({placeholders})", dead_ids)
                removed_by_link = cursor.rowcount
            cursor.execute(f"DELETE FROM jobs WHERE {AGE_CONDITION}", (MAX_JOB_AGE_DAYS,))
            removed_by_age = cursor.rowcount
            cursor.execute(f"DELETE j {GONE_FROM_FEED}")
            removed_from_feed = cursor.rowcount
    finally:
        connection.close()
    return removed_by_link, removed_by_age, removed_from_feed


def verify_jobs(simulate: bool = False, ignore_brake: bool = False) -> int:
    """Retorna o código de saída: 0 em caso de sucesso, 1 se a trava disparar."""
    rows, old_adzuna, gone_from_feed = _load_jobs()

    # A conexão fica fechada durante os testes, que podem demorar
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        reasons = list(executor.map(_check_job, rows))

    dead_ids = []
    for row, reason in zip(rows, reasons):
        if reason:
            dead_ids.append(row[0])
            print(f"Vaga fora do ar [{row[0]}] ({row[2]}, {reason}): {row[1]}")

    print(f"Links testados: {len(rows)} vagas, {len(dead_ids)} fora do ar.")
    print(f"Adzuna com mais de {MAX_JOB_AGE_DAYS} dias: {old_adzuna}.")
    print(f"Fora da listagem da API/RSS: {gone_from_feed}.")

    over_limit = (
        len(dead_ids) >= MIN_DEAD_FOR_BRAKE
        and len(dead_ids) * 100 > len(rows) * MAX_REMOVAL_PERCENT
    )
    braked = over_limit and not ignore_brake
    if braked:
        print(
            f"ERRO: o teste de links removeria {len(dead_ids)} de {len(rows)} vagas "
            f"(mais de {MAX_REMOVAL_PERCENT}%). Nenhuma será removida pelo link; a "
            "remoção por idade segue. Confira com --simular e, se estiver certo, "
            "rode com --ignorar-trava."
        )
        dead_ids = []
    elif over_limit:
        print("Aviso: trava ignorada a pedido.")

    if simulate:
        print(
            f"Simulação: nada foi removido (sairiam {len(dead_ids)} pelo link, "
            f"{old_adzuna} por idade e {gone_from_feed} fora da listagem)."
        )
    else:
        removed_by_link, removed_by_age, removed_from_feed = _delete_jobs(dead_ids)
        print(
            f"Removidas: {removed_by_link} pelo link, {removed_by_age} por idade "
            f"e {removed_from_feed} fora da listagem."
        )
    return 1 if braked else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifica as vagas salvas no MySQL.")
    parser.add_argument(
        "--simular", action="store_true", help="mostra o que sairia, sem apagar nada"
    )
    parser.add_argument(
        "--ignorar-trava",
        action="store_true",
        help="remove pelo link mesmo acima do limite; use depois de ver a simulação",
    )
    args = parser.parse_args(argv)
    # Títulos com caracteres raros não podem derrubar o console do Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    return verify_jobs(simulate=args.simular, ignore_brake=args.ignorar_trava)


if __name__ == "__main__":
    sys.exit(main())

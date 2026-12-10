"""Aprovação manual de um item da quarentena.

O item guarda só a URL e um trecho do texto, então o worker baixa a página de
novo, extrai com o Gemini e valida como no pipeline. A aprovação não passa pelo
cache de URLs nem pelas assinaturas (foi uma pessoa que decidiu) e uma falha
nunca grava "dead": o item continua pendente.
"""
from urllib.parse import urljoin

import httpx
import pymysql

from scraper.errors import http_status_is_transient
from scraper.enrichment.gemini_client import GeminiStructuredOutputError
from scraper.enrichment.llm_extractor import RejectedJobPage, extract_job_from_html
from scraper.fetching.http_client import DEFAULT_HEADERS
from scraper.models.job import NormalizedJob
from scraper.normalization.job_normalizer import normalize_job
from scraper.panel import store
from scraper.panel.security import redact
from scraper.render.fallback import render_if_needed
from scraper.sources.ats_discovery import is_supported_discovery_url
from scraper.storage.json_store import (
    PROCESSED_JOBS_PATH,
    RAW_JOBS_PATH,
    StorageError,
    persist_jobs,
    persist_raw,
    utc_now,
)
from scraper.storage.mysql_store import persist_jobs_detailed, persist_jobs_to_mysql
from scraper.validation.job_validator import validate_job

MAX_REDIRECTS = 5
MAX_PAGE_BYTES = 2_000_000
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


class ApprovalError(RuntimeError):
    """Motivo (já sem segredos) mostrado na tela; o item continua pendente.

    `transient=True` marca falha que pode passar sozinha (rede, 429, 5xx, banco
    fora): só essas ganham tentativa automática.
    """

    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.transient = transient


def fetch_allowed_html(url: str, *, client: httpx.Client | None = None) -> str:
    """Baixa só HTTPS dos domínios permitidos, conferindo cada redirecionamento.

    Os redirecionamentos são seguidos à mão, para o destino ser conferido antes
    de qualquer requisição a ele.
    """
    if not is_supported_discovery_url(url):
        raise ApprovalError("A URL não é HTTPS de um domínio permitido; nada foi baixado.")

    own_client = client is None
    if own_client:
        client = httpx.Client(headers=DEFAULT_HEADERS, timeout=10.0, follow_redirects=False)
    try:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            with client.stream("GET", current) as response:
                location = response.headers.get("location")
                if response.status_code in REDIRECT_STATUSES and location:
                    target = urljoin(current, location)
                    if not is_supported_discovery_url(target):
                        raise ApprovalError(
                            "A página redirecionou para fora dos domínios permitidos; "
                            "o destino não foi baixado."
                        )
                    current = target
                    continue
                if response.status_code != 200:
                    raise ApprovalError(
                        f"A página respondeu HTTP {response.status_code}.",
                        transient=http_status_is_transient(response.status_code),
                    )
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_PAGE_BYTES:
                        raise ApprovalError("A página é grande demais para analisar.")
                return bytes(body).decode(response.encoding or "utf-8", errors="replace")
        raise ApprovalError("Redirecionamentos demais.")
    except httpx.HTTPError as err:
        raise ApprovalError(f"Erro de rede ao baixar a página ({type(err).__name__}).") from err
    finally:
        if own_client:
            client.close()


def approve_quarantine_item(
    item: dict,
    *,
    client: httpx.Client | None = None,
    gemini_client=None,
    renderer=None,
    raw_path=RAW_JOBS_PATH,
    processed_path=PROCESSED_JOBS_PATH,
) -> dict[str, int]:
    """Publica o item ou levanta ApprovalError. Devolve as contagens da execução."""
    if item.get("job_json"):
        return approve_reviewed_job(item, processed_path=processed_path)
    url = item["url"]
    page = fetch_allowed_html(url, client=client)
    # Reserva: página que só existe com JavaScript (domínios de RENDER_DOMAINS)
    page, _ = render_if_needed(url, page, renderer=renderer)

    try:
        raw_job = extract_job_from_html(
            url, page, client=gemini_client, cache_rejection=False
        )
    except RejectedJobPage as err:
        raise ApprovalError(str(err)) from err
    except GeminiStructuredOutputError as err:
        raise ApprovalError(f"Falha na extração com o Gemini: {redact(str(err))}") from err
    except ValueError as err:
        raise ApprovalError(f"Não foi possível ler a página: {redact(str(err))}") from err

    try:
        job = normalize_job(raw_job)
    except ValueError as err:
        raise ApprovalError(f"A vaga extraída é inválida: {redact(str(err))}") from err
    reasons = validate_job(job, skip_link_check=True)
    if reasons:
        raise ApprovalError("A validação recusou a vaga: " + ", ".join(reasons))

    try:
        saved = persist_jobs_to_mysql([job], raise_on_error=True)
    except pymysql.MySQLError as err:
        raise ApprovalError(f"Erro ao gravar no MySQL ({type(err).__name__}).") from err
    if saved == 0:
        raise ApprovalError(
            "Já existe uma vaga com o mesmo título, empresa e cidade; nada foi gravado."
        )

    now = utc_now()
    try:
        persist_raw(raw_path, "ats_discovery", [raw_job.model_dump(mode="json")], seen_at=now)
        persist_jobs(processed_path, [job], NormalizedJob, seen_at=now)
    except StorageError as err:
        print(f"Storage error (json): {err}")  # a vaga já está no MySQL

    store.mark_quarantine_approved(item["id"])
    return {"found": 1, "valid": 1, "invalid": 0, "saved": saved}


def approve_reviewed_job(item: dict, *, processed_path=PROCESSED_JOBS_PATH) -> dict[str, int]:
    """Publica uma vaga guardada na revisão de qualidade (score de 50 a 74).

    A vaga já foi coletada, normalizada e validada: nada é baixado nem enviado
    ao Gemini. Uma pessoa decidiu publicar, então o score não barra de novo.
    """
    try:
        job = NormalizedJob.model_validate_json(item["job_json"])
    except ValueError as err:
        raise ApprovalError(f"A vaga guardada na revisão está inválida: {redact(str(err))}") from err
    try:
        result = persist_jobs_detailed([job], raise_on_error=True)
    except pymysql.MySQLError as err:
        raise ApprovalError(f"Erro ao gravar no MySQL ({type(err).__name__}).") from err
    if result.saved == 0 and result.unchanged == 0:
        raise ApprovalError(
            "Já existe uma vaga igual publicada; nada foi gravado."
        )
    now = utc_now()
    try:
        persist_jobs(processed_path, [job], NormalizedJob, seen_at=now)
    except StorageError as err:
        print(f"Storage error (json): {err}")
    store.mark_quarantine_approved(item["id"])
    return {"found": 1, "valid": 1, "invalid": 0, "saved": result.saved}

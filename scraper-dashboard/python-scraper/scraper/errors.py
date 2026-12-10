"""Erros transitórios x permanentes (base do retry automático da Fase 2).

Transitório = pode dar certo se tentar de novo mais tarde: rede, timeout, HTTP
429, 5xx e banco fora do ar. Permanente = tentar de novo não adianta: chave
inválida, HTTP 4xx (fora o 429), dado inválido, tabela ausente.
"""
import httpx
import pymysql

TRANSIENT_HTTP_STATUSES = {408, 429}
# 1040 conexões demais, 1205 lock wait, 1213 deadlock, 2002/2003 sem conexão,
# 2006/2013 conexão perdida. 1045 (senha), 1044 e 1049 (banco inexistente) NÃO entram.
TRANSIENT_DB_CODES = {1040, 1205, 1213, 2002, 2003, 2006, 2013}
_PERMANENT_TRANSPORT = (httpx.UnsupportedProtocol, httpx.InvalidURL)


class TransientSourceError(RuntimeError):
    """Falha que vale tentar de novo (rede, timeout, 429, 5xx)."""


def http_status_is_transient(status: int | None) -> bool:
    return status is not None and (status in TRANSIENT_HTTP_STATUSES or status >= 500)


def _is_transient_single(err: BaseException) -> bool:
    if isinstance(err, TransientSourceError) or getattr(err, "transient", False) is True:
        return True
    if isinstance(err, httpx.HTTPStatusError):
        return http_status_is_transient(err.response.status_code)
    if isinstance(err, _PERMANENT_TRANSPORT):
        return False
    if isinstance(err, httpx.TransportError):  # timeout, conexão recusada, leitura, protocolo
        return True
    if isinstance(err, (TimeoutError, ConnectionError)):
        return True
    if isinstance(err, pymysql.err.OperationalError):
        return bool(err.args) and err.args[0] in TRANSIENT_DB_CODES
    if isinstance(err, pymysql.err.InterfaceError):  # conexão já fechada
        return True
    # google-genai: APIError com .code (429 e 5xx são transitórios)
    code = getattr(err, "code", None)
    if isinstance(code, int) and type(err).__module__.startswith("google."):
        return http_status_is_transient(code)
    return False


def is_transient(err: BaseException | None) -> bool:
    """Vale para o erro ou qualquer causa explícita dele (`raise X from Y`)."""
    seen: set[int] = set()
    while err is not None and id(err) not in seen:
        seen.add(id(err))
        if _is_transient_single(err):
            return True
        err = err.__cause__
    return False


def describe_error(err: BaseException) -> str:
    """Texto curto e sem segredos (só tipo e status; mensagens do httpx trazem a URL com chaves)."""
    cause = err
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, httpx.HTTPStatusError):
            return f"HTTP {cause.response.status_code}"
        cause = cause.__cause__
    if isinstance(err, pymysql.MySQLError) and err.args and isinstance(err.args[0], int):
        return f"{type(err).__name__} {err.args[0]}"
    return type(err).__name__

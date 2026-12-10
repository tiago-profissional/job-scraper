"""Classificação de erros: o que merece retry e o que não."""
import httpx
import pymysql
import pytest

from scraper.errors import TransientSourceError, describe_error, is_transient


def status_error(code):
    request = httpx.Request("GET", "https://api.example.test/jobs?api_key=SEGREDO")
    return httpx.HTTPStatusError("erro", request=request, response=httpx.Response(code, request=request))


@pytest.mark.parametrize("err", [
    httpx.ConnectError("recusada"),
    httpx.ReadTimeout("lento"),
    httpx.ConnectTimeout("lento"),
    httpx.RemoteProtocolError("cortou"),
    status_error(429), status_error(500), status_error(502), status_error(503), status_error(504),
    status_error(408),
    TimeoutError(), ConnectionResetError(),
    pymysql.err.OperationalError(2003, "Can't connect"),
    pymysql.err.OperationalError(2006, "gone away"),
    pymysql.err.OperationalError(1213, "deadlock"),
    pymysql.err.InterfaceError(0, ""),
    TransientSourceError("API fora"),
])
def test_transient_errors(err):
    assert is_transient(err) is True


@pytest.mark.parametrize("err", [
    status_error(400), status_error(401), status_error(403), status_error(404), status_error(410),
    httpx.UnsupportedProtocol("sem esquema"),
    ValueError("json inválido"), RuntimeError("chave ausente"), KeyError("x"),
    pymysql.err.OperationalError(1045, "Access denied"),
    pymysql.err.OperationalError(1049, "Unknown database"),
    pymysql.err.ProgrammingError(1146, "Table doesn't exist"),
    pymysql.err.IntegrityError(1062, "Duplicate"),
    None,
])
def test_permanent_errors(err):
    assert is_transient(err) is False


def test_cause_chain_is_followed_but_suppressed_causes_are_not():
    try:
        try:
            raise httpx.ConnectError("sem rede")
        except httpx.ConnectError as inner:
            raise RuntimeError("falha na API") from inner
    except RuntimeError as wrapped:
        assert is_transient(wrapped) is True

    try:
        try:
            raise httpx.ConnectError("sem rede")
        except httpx.ConnectError:
            raise RuntimeError("falha na API") from None
    except RuntimeError as hidden:
        assert is_transient(hidden) is False


def test_error_with_transient_flag_and_google_style_codes():
    flagged = RuntimeError("x")
    flagged.transient = True
    assert is_transient(flagged)

    class FakeApiError(Exception):
        __module__ = "google.genai.errors"

        def __init__(self, code):
            self.code = code

    assert is_transient(FakeApiError(429)) and is_transient(FakeApiError(503))
    assert not is_transient(FakeApiError(400)) and not is_transient(FakeApiError(401))


def test_describe_error_never_leaks_the_url_or_keys():
    text = describe_error(status_error(503))
    assert text == "HTTP 503" and "SEGREDO" not in text
    assert describe_error(httpx.ConnectError("https://x.test?key=SEGREDO")) == "ConnectError"
    assert describe_error(pymysql.err.OperationalError(2003, "Can't connect to 10.0.0.1")) == "OperationalError 2003"

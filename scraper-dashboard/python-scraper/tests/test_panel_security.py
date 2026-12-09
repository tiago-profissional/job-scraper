"""Painel: token, Host, página /admin, filtro de segredos e banner. Sem banco."""
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from scraper.panel import __main__ as panel_main
from scraper.panel import security
from scraper.panel.app import create_app
from scraper.panel.approval import ApprovalError, fetch_allowed_html

TOKEN = "t" * 32
PROTECTED = [
    ("GET", "/sources"),
    ("PATCH", "/sources/adzuna"),
    ("POST", "/sources/adzuna/run"),
    ("GET", "/runs"),
    ("GET", "/runs/1"),
    ("POST", "/runs/1/retry"),
    ("GET", "/jobs/staging"),
    ("POST", "/jobs/1/approve"),
    ("POST", "/jobs/1/reject"),
    ("GET", "/metrics/summary"),
]


@pytest.fixture
def client():
    return TestClient(create_app(TOKEN), base_url="http://127.0.0.1")


# ---------- token ----------

@pytest.mark.parametrize("value", [None, "", "curto"])
def test_panel_refuses_to_start_without_a_strong_token(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    else:
        monkeypatch.setenv("ADMIN_TOKEN", value)

    with pytest.raises(security.PanelConfigError):
        create_app()


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer errado"},
        {"Authorization": TOKEN},  # sem o esquema Bearer
        {"Authorization": "Basic " + TOKEN},
        {"Authorization": "Bearer " + TOKEN + "x"},
    ],
)
@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_protected_routes_need_the_admin_token(client, method, path, headers):
    response = client.request(method, path, headers=headers, json={"enabled": False})

    assert response.status_code == 401
    assert TOKEN not in response.text


def test_token_is_not_accepted_in_the_url(client):
    assert client.get("/sources", params={"token": TOKEN}).status_code == 401


def test_health_and_admin_page_are_open_but_show_no_data(client):
    assert client.get("/health").status_code == 200
    page = client.get("/admin")
    assert page.status_code == 200
    assert "Painel do scraper" in page.text
    assert client.get("/admin/app.js").status_code == 200
    assert client.get("/admin/app.css").status_code == 200
    assert TOKEN not in page.text


def test_responses_carry_security_headers_and_no_docs(client):
    response = client.get("/admin")

    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_admin_page_does_not_inject_server_text_as_html():
    script = (security.__file__.replace("security.py", "static/admin.js"))
    code = open(script, encoding="utf-8").read()

    assert "innerHTML" not in code
    assert "insertAdjacentHTML" not in code
    assert "document.write" not in code


@pytest.mark.parametrize("host", ["evil.example", "192.168.0.10", "0.0.0.0"])
def test_only_local_host_headers_are_served(host):
    other = TestClient(create_app(TOKEN), base_url=f"http://{host}")

    assert other.get("/health").status_code == 400


# ---------- segredos ----------

def test_redact_hides_environment_secrets_and_query_keys(monkeypatch):
    monkeypatch.setenv("FAKE_API_KEY", "valor-secreto-123")
    monkeypatch.setenv("DB_PASSWORD", "senha-do-banco")

    text = security.redact(
        "GET https://api.example/x?app_key=abc999&page=2 falhou com valor-secreto-123 "
        "e senha-do-banco"
    )

    for secret in ("abc999", "valor-secreto-123", "senha-do-banco"):
        assert secret not in text
    assert "page=2" in text


def test_safe_error_is_redacted_and_limited(monkeypatch):
    monkeypatch.setenv("FAKE_API_KEY", "valor-secreto-123")

    message = security.safe_error(RuntimeError("x" * 5000 + " valor-secreto-123"))

    assert len(message) <= security.MAX_ERROR_LENGTH
    assert "valor-secreto-123" not in message


# ---------- host e banco na inicialização ----------

def test_banner_shows_host_and_database_but_never_the_password(monkeypatch):
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "3306")
    monkeypatch.setenv("DB_NAME", "banco_de_teste")
    monkeypatch.setenv("DB_PASSWORD", "segredo123")

    banner = security.database_banner()

    assert "127.0.0.1:3306/banco_de_teste" in banner
    assert "segredo123" not in banner
    assert "ATENÇÃO" not in banner


def test_banner_warns_when_the_database_is_not_local(monkeypatch):
    monkeypatch.setenv("DB_HOST", "mysql.exemplo.com")

    assert "ATENÇÃO" in security.database_banner()


def test_api_startup_prints_host_and_database_and_binds_to_localhost(monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    monkeypatch.setenv("DB_NAME", "banco_de_teste")
    monkeypatch.setenv("DB_PASSWORD", "segredo123")
    monkeypatch.setenv("PANEL_HOST", "0.0.0.0")  # não deve ter efeito

    with patch.object(panel_main.uvicorn, "run") as run:
        assert panel_main.main() == 0

    output = capsys.readouterr().out
    assert run.call_args.kwargs["host"] == "127.0.0.1"
    assert "127.0.0.1" in output and "banco_de_teste" in output
    assert "segredo123" not in output and TOKEN not in output


def test_api_does_not_start_without_token(monkeypatch, capsys):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)

    with patch.object(panel_main.uvicorn, "run") as run:
        assert panel_main.main() == 2

    run.assert_not_called()
    assert "ADMIN_TOKEN" in capsys.readouterr().out


# ---------- download restrito da aprovação ----------

ALLOWED = "https://jobs.lever.co/acme/123"
PAGE = "<html><body><h1>Vaga</h1></body></html>"


def make_client(handler):
    calls = []

    def recording(request):
        calls.append(str(request.url))
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(recording), follow_redirects=False)
    return client, calls


def redirect(location, status=302):
    return httpx.Response(status, headers={"location": location})


@pytest.mark.parametrize(
    "url",
    [
        "http://jobs.lever.co/acme/123",  # sem HTTPS
        "https://evil.example/jobs/1",  # domínio fora da lista
        "https://jobs.lever.co.evil.example/1",  # sufixo enganoso
        "https://evil.example/?u=https://jobs.lever.co/x",
        "ftp://jobs.lever.co/x",
        "https:///sem-host",
    ],
)
def test_approval_downloads_only_https_from_allowed_domains(url):
    client, calls = make_client(lambda request: httpx.Response(200, text=PAGE))

    with pytest.raises(ApprovalError):
        fetch_allowed_html(url, client=client)

    assert calls == []  # nem tentou baixar


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/vaga",
        "http://jobs.lever.co/acme/123",  # rebaixa para HTTP
        "http://127.0.0.1:8000/admin",
        "https://jobs.lever.co.evil.example/1",
    ],
)
def test_approval_checks_the_redirect_target_before_downloading_it(target):
    client, calls = make_client(lambda request: redirect(target))

    with pytest.raises(ApprovalError, match="redirecionou"):
        fetch_allowed_html(ALLOWED, client=client)

    assert calls == [ALLOWED]  # o destino nunca foi requisitado


def test_approval_follows_redirects_inside_allowed_domains():
    def handler(request):
        if request.url.path == "/acme/123":
            return redirect("/acme/vaga-final")
        return httpx.Response(200, text=PAGE)

    client, calls = make_client(handler)

    assert fetch_allowed_html(ALLOWED, client=client) == PAGE
    assert calls == [ALLOWED, "https://jobs.lever.co/acme/vaga-final"]


def test_approval_stops_redirect_loops():
    client, _ = make_client(lambda request: redirect(ALLOWED))

    with pytest.raises(ApprovalError, match="Redirecionamentos demais"):
        fetch_allowed_html(ALLOWED, client=client)


def test_approval_reports_http_and_network_errors_without_details():
    client, _ = make_client(lambda request: httpx.Response(404))
    with pytest.raises(ApprovalError, match="HTTP 404"):
        fetch_allowed_html(ALLOWED, client=client)

    def broken(request):
        raise httpx.ConnectError("falha em https://x/?api_key=abc999")

    client, _ = make_client(broken)
    with pytest.raises(ApprovalError) as error:
        fetch_allowed_html(ALLOWED, client=client)
    assert "ConnectError" in str(error.value) and "abc999" not in str(error.value)


def test_approval_rejects_huge_pages():
    client, _ = make_client(lambda request: httpx.Response(200, content=b"x" * 3_000_000))

    with pytest.raises(ApprovalError, match="grande demais"):
        fetch_allowed_html(ALLOWED, client=client)

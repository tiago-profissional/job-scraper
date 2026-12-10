"""Quando renderizar, domínios permitidos e limites (sem navegador nem banco)."""
import pytest

from scraper.render import policy

ASHBY = "https://jobs.ashbyhq.com/acme/1234"
SHELL = "<html><head><title>Vaga</title></head><body><p>You need to enable JavaScript to run this app.</p></body></html>"
LONG_TEXT = "Responsabilidades e requisitos da vaga. " * 60  # bem acima de 1500 caracteres


def page(text: str) -> str:
    return f"<html><body><main><p>{text}</p></main></body></html>"


def test_ashby_spa_shell_needs_rendering():
    assert policy.needs_rendering(ASHBY, SHELL)


def test_ashby_page_with_full_text_does_not_need_rendering():
    assert not policy.needs_rendering(ASHBY, page(LONG_TEXT))


def test_js_marker_in_a_long_page_does_not_trigger_rendering():
    text = LONG_TEXT + " You need to enable JavaScript to run this app."
    assert not policy.needs_rendering(ASHBY, page(text))


def test_js_marker_in_a_mid_size_page_triggers_rendering():
    text = ("Texto da vaga. " * 40) + " You need to enable JavaScript to run this app."
    assert policy.MIN_TEXT_CHARS < len(policy.visible_text(page(text))) < policy.MARKER_MAX_TEXT_CHARS
    assert policy.needs_rendering(ASHBY, page(text))


@pytest.mark.parametrize("url", [
    "https://jobs.lever.co/acme/1",                 # permitido para descoberta, mas não é dinâmico
    "https://job-boards.greenhouse.io/acme/jobs/1",
    "http://jobs.ashbyhq.com/acme/1",               # sem HTTPS
    "https://ashbyhq.com.evil.example/acme/1",      # domínio parecido
    "https://evil.example/ashbyhq.com",
    "not a url",
])
def test_other_urls_never_need_rendering(url):
    assert not policy.is_render_allowed(url)
    assert not policy.needs_rendering(url, SHELL)


def test_ashby_hosts_are_allowed():
    assert policy.is_render_allowed("https://jobs.ashbyhq.com/acme/1")
    assert policy.is_render_allowed("https://ashbyhq.com/x")


@pytest.mark.parametrize("host,private", [
    ("localhost", True), ("127.0.0.1", True), ("10.0.0.5", True), ("192.168.1.1", True),
    ("169.254.169.254", True), ("::1", True), ("intranet", True), ("printer.local", True),
    ("api.ashbyhq.com", False), ("8.8.8.8", False), (None, True),
])
def test_private_hosts(host, private):
    assert policy.is_private_host(host) is private


def test_limits_have_safe_defaults_and_hard_caps(monkeypatch):
    for name in ("RENDER_MAX_CONCURRENT", "RENDER_PAGE_TIMEOUT_S", "RENDER_MAX_PAGES", "RENDER_WAIT_S"):
        monkeypatch.delenv(name, raising=False)
    assert (policy.max_concurrent(), policy.page_timeout_s(), policy.max_pages()) == (2, 20, 50)

    monkeypatch.setenv("RENDER_MAX_CONCURRENT", "999")
    monkeypatch.setenv("RENDER_PAGE_TIMEOUT_S", "9999")
    monkeypatch.setenv("RENDER_MAX_PAGES", "999999")
    monkeypatch.setenv("RENDER_WAIT_S", "999999")
    assert policy.max_concurrent() == policy.HARD_MAX_CONCURRENT == 4
    assert policy.page_timeout_s() == policy.HARD_PAGE_TIMEOUT_S == 60
    assert policy.max_pages() == policy.HARD_MAX_PAGES
    assert policy.client_wait_s() == policy.HARD_WAIT_S

    monkeypatch.setenv("RENDER_MAX_CONCURRENT", "0")
    monkeypatch.setenv("RENDER_PAGE_TIMEOUT_S", "abc")
    assert policy.max_concurrent() == 1
    assert policy.page_timeout_s() == 20

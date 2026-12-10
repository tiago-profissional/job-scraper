"""Quando renderizar e o que o navegador pode acessar. Não importa o Playwright."""
import ipaddress
import os
from urllib.parse import urlsplit

from scraper.parsing.html_cleaner import clean_html_for_llm

# Domínios (dentro de ALLOWED_DISCOVERY_DOMAINS) cuja página de vaga só existe
# depois do JavaScript. Confirmado: jobs.ashbyhq.com entrega ao httpx apenas
# "You need to enable JavaScript to run this app." (89 caracteres).
RENDER_DOMAINS = ("ashbyhq.com",)
MIN_TEXT_CHARS = 400
MARKER_MAX_TEXT_CHARS = 1500  # aviso de "ative o JavaScript" numa página longa não conta
JS_MARKERS = (
    "enable javascript",
    "javascript is required",
    "requires javascript",
    "javascript must be enabled",
)

DEFAULT_MAX_CONCURRENT, HARD_MAX_CONCURRENT = 2, 4
DEFAULT_PAGE_TIMEOUT_S, HARD_PAGE_TIMEOUT_S = 20, 60
DEFAULT_MAX_PAGES, HARD_MAX_PAGES = 50, 500
DEFAULT_WAIT_S, HARD_WAIT_S = 60, 300


def _bounded_int(name: str, default: int, hard_max: int) -> int:
    raw = os.getenv(name, "").strip()
    value = int(raw) if raw.isdigit() else default
    return max(1, min(value, hard_max))


def max_concurrent() -> int:
    return _bounded_int("RENDER_MAX_CONCURRENT", DEFAULT_MAX_CONCURRENT, HARD_MAX_CONCURRENT)


def page_timeout_s() -> int:
    return _bounded_int("RENDER_PAGE_TIMEOUT_S", DEFAULT_PAGE_TIMEOUT_S, HARD_PAGE_TIMEOUT_S)


def max_pages() -> int:
    return _bounded_int("RENDER_MAX_PAGES", DEFAULT_MAX_PAGES, HARD_MAX_PAGES)


def client_wait_s() -> int:
    return _bounded_int("RENDER_WAIT_S", DEFAULT_WAIT_S, HARD_WAIT_S)


def _host_in(url: str, domains: tuple[str, ...]) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return bool(
        parts.scheme == "https"
        and host
        and any(host == d or host.endswith("." + d) for d in domains)
    )


def is_render_allowed(url: str) -> bool:
    """HTTPS, domínio permitido para descoberta E domínio que usa JavaScript."""
    from scraper.sources.ats_discovery import is_supported_discovery_url  # evita ciclo

    return is_supported_discovery_url(url) and _host_in(url, RENDER_DOMAINS)


def is_navigation_allowed(url: str) -> bool:
    """Navegação de documentos: só HTTPS em ALLOWED_DISCOVERY_DOMAINS."""
    from scraper.sources.ats_discovery import is_supported_discovery_url

    return is_supported_discovery_url(url)


def is_private_host(hostname: str | None) -> bool:
    """localhost, IPs privados/loopback/link-local e nomes sem ponto."""
    host = (hostname or "").strip("[]").lower()
    if not host or host == "localhost" or host.endswith((".local", ".internal")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return not address.is_global


def visible_text(html: str) -> str:
    return clean_html_for_llm(html)


def needs_rendering(url: str, html: str) -> bool:
    """O httpx não bastou: domínio dinâmico e página sem o conteúdo da vaga."""
    if not is_render_allowed(url):
        return False
    text = visible_text(html)
    if len(text) < MIN_TEXT_CHARS:
        return True
    return len(text) < MARKER_MAX_TEXT_CHARS and any(m in text.lower() for m in JS_MARKERS)

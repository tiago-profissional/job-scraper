"""Renderiza uma página com Playwright (Chromium headless).

Regras:
- só HTTPS em ALLOWED_DISCOVERY_DOMAINS. O Chromium não consulta o guard no
  destino de um redirecionamento, então o documento principal é buscado com
  `route.fetch(max_redirects=0)` e cada redirecionamento é conferido ANTES de
  o navegador ir até ele. Iframes de outros documentos são bloqueados. O
  endereço final também é conferido;
- nada de login, CAPTCHA ou desafio anti-bot: se aparecer, o resultado é
  "blocked" e nada é resolvido, contornado ou repetido;
- sem stealth, proxy, cookies guardados ou User-Agent falso; um contexto novo por página;
- imagens, fontes e mídia são bloqueadas; subrequisições só HTTPS e nunca para
  rede privada ou localhost.
"""
import asyncio
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from scraper.render import policy

BLOCK_STATUSES = {401, 403, 429}
BLOCK_MARKERS = (
    "captcha",
    "verify you are human",
    "verify you are a human",
    "just a moment",
    "checking your browser",
    "unusual traffic",
    "access denied",
    "attention required",
)
LOGIN_MAX_TEXT_CHARS = 3000
CHALLENGE_MAX_TEXT_CHARS = 2000
BLOCKED_RESOURCE_TYPES = {"image", "font", "media"}
INLINE_SCHEMES = {"data", "blob", "about"}
POLL_SECONDS = 0.5
MAX_REDIRECTS = 5
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


@dataclass
class RenderResult:
    status: str  # done | blocked | failed | timeout
    html: str | None = None
    http_status: int | None = None
    reason: str | None = None


def looks_blocked(http_status: int | None, text: str, has_password_field: bool) -> str | None:
    """Motivo do bloqueio (login, CAPTCHA, desafio, 401/403/429) ou None."""
    if http_status in BLOCK_STATUSES:
        return f"HTTP {http_status}: acesso negado ou limitado; não foi contornado."
    lowered = text.lower()
    if len(text) < CHALLENGE_MAX_TEXT_CHARS and any(m in lowered for m in BLOCK_MARKERS):
        return "A página pede CAPTCHA ou desafio anti-bot; não foi contornado."
    if has_password_field and len(text) < LOGIN_MAX_TEXT_CHARS:
        return "A página exige login; não foi contornado."
    return None


async def _route_guard(route, state: dict) -> None:
    request = route.request
    parts = urlsplit(request.url)
    if request.resource_type in BLOCKED_RESOURCE_TYPES:
        await route.abort()
    elif parts.scheme in INLINE_SCHEMES:
        await route.continue_()
    elif parts.scheme != "https":
        await route.abort()
    elif request.resource_type == "document":
        await _guard_document(route, state)
    elif policy.is_private_host(parts.hostname):
        await route.abort()
    else:
        await route.continue_()


async def _guard_document(route, state: dict) -> None:
    request = route.request
    if request.frame.parent_frame is not None:  # iframe: não é preciso para a vaga
        await route.abort()
        return
    if not policy.is_navigation_allowed(request.url):
        state["blocked_navigation"] = request.url
        await route.abort()
        return
    try:
        response = await route.fetch(max_redirects=0)
    except Exception as err:
        state["fetch_error"] = type(err).__name__
        await route.abort()
        return
    location = response.headers.get("location")
    if response.status in REDIRECT_STATUSES and location:
        target = urljoin(request.url, location)
        state["redirect" if policy.is_navigation_allowed(target) else "blocked_navigation"] = target
        await route.abort()  # o destino só é aberto depois de conferido, em _navigate
        return
    await route.fulfill(response=response)


async def _navigate(context, url: str, state: dict, deadline: float):
    """Abre `url` seguindo os redirecionamentos um a um, numa página nova por salto.

    Devolve (page, response, None) ou (None, None, RenderResult com a falha).
    """
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        state.pop("redirect", None)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, None, RenderResult("timeout", reason="A página não carregou a tempo.")
        page = await context.new_page()
        try:
            response = await page.goto(
                current, wait_until="domcontentloaded", timeout=remaining * 1000
            )
            return page, response, None
        except Exception as err:  # abortada pelo guard, erro de rede ou prazo
            await page.close()  # evita a navegação para a página de erro do Chromium
            if state.get("blocked_navigation"):
                return None, None, RenderResult(
                    "failed",
                    reason="A página redirecionou para fora dos domínios permitidos; "
                    "o destino não foi aberto.",
                )
            if state.get("redirect"):
                current = state["redirect"]
                continue
            if state.get("fetch_error"):
                return None, None, RenderResult(
                    "failed", reason=f"Falha ao baixar a página ({state['fetch_error']})."
                )
            if type(err).__name__ == "TimeoutError":
                return None, None, RenderResult("timeout", reason="A página não carregou a tempo.")
            return None, None, RenderResult(
                "failed", reason=f"Falha ao abrir a página ({type(err).__name__})."
            )
    return None, None, RenderResult("failed", reason="Redirecionamentos demais.")


async def _render(browser, url: str, timeout_s: float) -> RenderResult:
    context = await browser.new_context(accept_downloads=False, service_workers="block")
    state: dict = {}
    try:
        await context.route("**/*", lambda route: _route_guard(route, state))
        deadline = time.monotonic() + timeout_s
        page, response, failure = await _navigate(context, url, state, deadline)
        if failure:
            return failure

        http_status = response.status if response else None
        html = ""
        text = ""
        while True:
            if not policy.is_navigation_allowed(page.url):
                return RenderResult(
                    "failed", http_status=http_status,
                    reason="O endereço final está fora dos domínios permitidos.",
                )
            html = await page.content()
            text = policy.visible_text(html)
            has_password = await page.locator("input[type=password]").count() > 0
            blocked = looks_blocked(http_status, text, has_password)
            if blocked:
                return RenderResult("blocked", http_status=http_status, reason=blocked)
            if http_status and http_status >= 400:
                return RenderResult(
                    "failed", http_status=http_status, reason=f"A página respondeu HTTP {http_status}."
                )
            if len(text) >= policy.MIN_TEXT_CHARS:
                return RenderResult("done", html=html, http_status=http_status)
            if time.monotonic() >= deadline:
                return RenderResult(
                    "failed", http_status=http_status,
                    reason="O conteúdo da vaga não apareceu depois de renderizar.",
                )
            await asyncio.sleep(POLL_SECONDS)
    finally:
        await context.close()


async def render_page(browser, url: str, *, timeout_s: float | None = None) -> RenderResult:
    """Renderiza `url` com limite de tempo. Nunca levanta por causa da página."""
    timeout = float(timeout_s or policy.page_timeout_s())
    if not policy.is_render_allowed(url):
        return RenderResult("failed", reason="URL fora dos domínios permitidos para renderização.")
    try:
        return await asyncio.wait_for(_render(browser, url, timeout), timeout=timeout + 10)
    except asyncio.TimeoutError:
        return RenderResult("timeout", reason="A renderização passou do limite de tempo.")
    except Exception as err:
        return RenderResult("failed", reason=f"Erro ao renderizar ({type(err).__name__}).")

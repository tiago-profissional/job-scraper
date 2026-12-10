"""Playwright de verdade (Chromium local), sem rede: as páginas vêm de fixtures.

O contexto do navegador é embrulhado para que o que o código deixaria seguir
para a internet (`continue_`) seja respondido por uma fixture. Assim os testes
vêem exatamente quais requisições teriam saído.
"""
import asyncio
import os

import pytest

from scraper.render import browser as render_browser
from scraper.render import policy

playwright_api = pytest.importorskip("playwright.async_api")

URL = "https://jobs.ashbyhq.com/acme/1234"
BODY = "Responsabilidades, requisitos e beneficios da vaga de engenharia. " * 12  # ~750 caracteres


def html_with_js(body: str = BODY, delay_ms: int = 300) -> str:
    return (
        "<html><head><title>Vaga</title></head><body><div id='app'></div>"
        "<noscript>You need to enable JavaScript to run this app.</noscript>"
        f"<script>setTimeout(()=>{{document.getElementById('app').textContent={body!r}}},{delay_ms})</script>"
        "</body></html>"
    )


class FixtureResponse:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, {k.lower(): v for k, v in headers.items()}, body


class FixtureRoute:
    def __init__(self, route, pages, served, delay_s):
        self._route, self._pages, self._served, self._delay_s = route, pages, served, delay_s

    @property
    def request(self):
        return self._route.request

    async def abort(self, *args, **kwargs):
        await self._route.abort(*args, **kwargs)

    async def _lookup(self):
        url = self._route.request.url
        self._served.append(url)
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        status, headers, body = self._pages.get(url, (404, {}, "nao existe"))
        return FixtureResponse(status, {"content-type": "text/html; charset=utf-8", **headers}, body)

    async def fetch(self, **kwargs):  # documento principal: a "rede" responde sem seguir redirects
        assert kwargs.get("max_redirects") == 0
        return await self._lookup()

    async def fulfill(self, response):
        await self._route.fulfill(status=response.status, headers=response.headers, body=response.body)

    async def continue_(self, **kwargs):
        response = await self._lookup()
        await self.fulfill(response)


class FixtureBrowser:
    def __init__(self, browser, pages, served, delay_s=0.0):
        self._browser, self._pages, self._served, self._delay_s = browser, pages, served, delay_s

    async def new_context(self, **kwargs):
        context = await self._browser.new_context(**kwargs)
        original_route = context.route

        async def route(pattern, handler):
            async def wrapped(r):
                await handler(FixtureRoute(r, self._pages, self._served, self._delay_s))

            await original_route(pattern, wrapped)

        context.route = route
        return context


def render(pages, *, url=URL, timeout_s=6, delay_s=0.0):
    served: list[str] = []

    async def main():
        async with playwright_api.async_playwright() as playwright:
            try:
                chromium = await playwright.chromium.launch(headless=True)
            except Exception as err:  # Chromium não instalado
                pytest.skip(f"Chromium do Playwright indisponível: {type(err).__name__}")
            try:
                fixture_browser = FixtureBrowser(chromium, pages, served, delay_s)
                return await render_browser.render_page(fixture_browser, url, timeout_s=timeout_s)
            finally:
                await chromium.close()

    return asyncio.run(main()), served


def test_javascript_content_is_captured_after_rendering():
    raw = html_with_js()
    assert "Responsabilidades" not in policy.visible_text(raw)  # o httpx não veria isto
    result, served = render({URL: (200, {}, raw)})

    assert result.status == "done" and result.http_status == 200
    assert "Responsabilidades, requisitos" in policy.visible_text(result.html)
    assert served == [URL]


def test_redirect_outside_allowed_domains_is_never_requested():
    evil = "https://evil.example/vaga"
    result, served = render({URL: (302, {"location": evil}, ""), evil: (200, {}, html_with_js())})

    assert result.status == "failed"
    assert "fora dos domínios permitidos" in result.reason
    assert evil not in served


def test_redirect_inside_allowed_domains_is_followed_hop_by_hop():
    other = "https://jobs.ashbyhq.com/acme/5678"
    result, served = render({URL: (301, {"location": "/acme/5678"}, ""), other: (200, {}, html_with_js())})

    assert result.status == "done"
    assert served == [URL, other]


def test_redirect_loop_gives_up():
    result, served = render({URL: (302, {"location": URL}, "")})

    assert result.status == "failed" and "Redirecionamentos demais" in result.reason
    assert len(served) == render_browser.MAX_REDIRECTS + 1


def test_iframes_are_blocked():
    page = (
        "<html><body><div id='app'></div><iframe src='https://jobs.ashbyhq.com/frame'></iframe>"
        f"<script>document.getElementById('app').textContent={BODY!r};</script></body></html>"
    )
    result, served = render({URL: (200, {}, page)})

    assert result.status == "done"
    assert served == [URL]


@pytest.mark.parametrize("status", [401, 403, 429])
def test_access_denied_is_reported_as_blocked_not_bypassed(status):
    result, served = render({URL: (status, {}, "<html><body>negado</body></html>")})

    assert result.status == "blocked" and result.http_status == status
    assert "não foi contornado" in result.reason
    assert served == [URL]  # uma única tentativa, sem repetir


def test_captcha_challenge_is_blocked():
    page = "<html><title>Just a moment...</title><body><p>Please verify you are human.</p></body></html>"
    result, served = render({URL: (200, {}, page)})

    assert result.status == "blocked" and "CAPTCHA" in result.reason
    assert served == [URL]


def test_login_wall_is_blocked():
    page = "<html><body><form><input name=user><input type=password name=pw><button>Entrar</button></form></body></html>"
    result, _ = render({URL: (200, {}, page)})

    assert result.status == "blocked" and "login" in result.reason


def test_images_insecure_and_private_subrequests_are_dropped():
    page = (
        "<html><body><div id='app'></div>"
        "<img src='https://jobs.ashbyhq.com/logo.png'>"
        "<script>fetch('http://jobs.ashbyhq.com/insecure').catch(()=>{});"
        "fetch('https://127.0.0.1/interno').catch(()=>{});"
        "fetch('https://192.168.0.10/interno').catch(()=>{});"
        f"document.getElementById('app').textContent={BODY!r};</script></body></html>"
    )
    result, served = render({URL: (200, {}, page)})

    assert result.status == "done"
    assert served == [URL]  # só o documento principal chegou à "rede"


class RecordingRoute:
    """Rota falsa: registra o que o guard decidiu, sem navegador."""

    def __init__(self, url, resource_type="script"):
        self.request = type("Request", (), {"url": url, "resource_type": resource_type})()
        self.decision = None

    async def abort(self, *args, **kwargs):
        self.decision = "abort"

    async def continue_(self, **kwargs):
        self.decision = "continue"


@pytest.mark.parametrize("url,resource_type,expected", [
    ("https://jobs.ashbyhq.com/app.js", "script", "continue"),
    ("https://api.ashbyhq.com/graphql", "fetch", "continue"),
    ("http://jobs.ashbyhq.com/app.js", "script", "abort"),        # sem TLS
    ("ws://jobs.ashbyhq.com/socket", "websocket", "abort"),
    ("ftp://jobs.ashbyhq.com/x", "other", "abort"),
    ("https://127.0.0.1/interno", "fetch", "abort"),              # rede privada
    ("https://localhost/interno", "xhr", "abort"),
    ("https://jobs.ashbyhq.com/logo.png", "image", "abort"),      # imagens, fontes e mídia
    ("https://jobs.ashbyhq.com/f.woff2", "font", "abort"),
    ("https://jobs.ashbyhq.com/v.mp4", "media", "abort"),
    ("data:text/plain,oi", "script", "continue"),
])
def test_route_guard_decisions(url, resource_type, expected):
    route = RecordingRoute(url, resource_type)
    asyncio.run(render_browser._route_guard(route, {}))

    assert route.decision == expected


def test_slow_page_ends_as_timeout():
    result, _ = render({URL: (200, {}, html_with_js())}, timeout_s=1, delay_s=4)

    assert result.status == "timeout"


def test_page_that_never_gets_content_fails_within_the_limit():
    page = "<html><body><div id='app'></div></body></html>"
    result, _ = render({URL: (200, {}, page)}, timeout_s=2)

    assert result.status == "failed" and "não apareceu" in result.reason


@pytest.mark.parametrize("url", [
    "http://jobs.ashbyhq.com/acme/1",
    "https://jobs.lever.co/acme/1",
    "https://evil.example/acme/1",
])
def test_urls_outside_render_domains_do_not_even_open_the_browser(url):
    result = asyncio.run(render_browser.render_page(None, url, timeout_s=2))

    assert result.status == "failed" and "fora dos domínios" in result.reason


@pytest.mark.skipif(os.getenv("RUN_LIVE_RENDER") != "1", reason="teste real: defina RUN_LIVE_RENDER=1")
def test_live_ashby_page_renders():
    live_url = os.environ.get("LIVE_RENDER_URL", "https://jobs.ashbyhq.com/linear")

    async def main():
        async with playwright_api.async_playwright() as playwright:
            chromium = await playwright.chromium.launch(headless=True)
            try:
                return await render_browser.render_page(chromium, live_url, timeout_s=20)
            finally:
                await chromium.close()

    result = asyncio.run(main())
    assert result.status == "done", result.reason

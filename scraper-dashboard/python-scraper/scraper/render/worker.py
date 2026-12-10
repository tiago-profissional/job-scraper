"""Worker de renderização: executa os pedidos de `render_requests` com Playwright.

    python -m scraper.render.worker [--once] [--max-concurrent N] [--page-timeout S] [--max-pages N]

Processo separado do painel e do main.py. Limites: páginas ao mesmo tempo
(RENDER_MAX_CONCURRENT, padrão 2, máximo 4), tempo por página
(RENDER_PAGE_TIMEOUT_S, padrão 20 s) e páginas por execução (RENDER_MAX_PAGES,
padrão 50). Só um worker por banco (trava GET_LOCK do MySQL).
"""
import argparse
import asyncio
import sys

import pymysql

from scraper.panel.security import database_banner, safe_error
from scraper.render import policy
from scraper.render import store
from scraper.render.browser import RenderResult, render_page

IDLE_POLL_SECONDS = 1.0
HARD_MARGIN_S = 15.0  # teto extra se o render_fn travar além do próprio limite


async def _handle(request: dict, render_fn, page_timeout: float) -> None:
    url = request["url"]
    if not policy.is_render_allowed(url):
        result = RenderResult("failed", reason="URL fora dos domínios permitidos para renderização.")
    else:
        try:
            result = await asyncio.wait_for(
                render_fn(url, page_timeout), timeout=page_timeout + HARD_MARGIN_S
            )
        except asyncio.TimeoutError:
            result = RenderResult("timeout", reason="A renderização passou do limite de tempo.")
        except Exception as err:
            result = RenderResult("failed", reason=safe_error(err))
    print(f"Renderização #{request['id']}: {result.status}"
          + (f" ({result.reason})" if result.reason else ""), flush=True)
    await asyncio.to_thread(
        store.finish, request["id"], result.status,
        html=result.html, http_status=result.http_status, reason=result.reason,
    )


async def serve(*, render_fn, max_concurrent: int, page_timeout: float, max_pages: int,
                once: bool = False, poll_seconds: float = IDLE_POLL_SECONDS) -> int:
    """Laço do worker. `render_fn(url, timeout_s)` é async e devolve um RenderResult."""
    lock = store.acquire_worker_lock()
    if lock is None:
        print("Já existe um worker de renderização neste banco; encerrando.")
        return 2
    print(f"Worker de renderização | {database_banner()} | "
          f"simultâneas: {max_concurrent} | tempo por página: {page_timeout:g}s | "
          f"máximo de páginas: {max_pages}", flush=True)
    tasks: set[asyncio.Task] = set()
    claimed = 0
    try:
        store.recover_stale()
        store.purge_old()
        while True:
            tasks = {t for t in tasks if not t.done()}
            if not store.lock_is_held(lock):
                print("A trava do worker foi perdida; encerrando.")
                return 1
            progressed = False
            while len(tasks) < max_concurrent and claimed < max_pages:
                request = await asyncio.to_thread(store.claim_next)
                if request is None:
                    break
                claimed += 1
                progressed = True
                tasks.add(asyncio.create_task(_handle(request, render_fn, page_timeout)))
            if claimed >= max_pages:
                print(f"Limite de {max_pages} páginas por execução atingido; encerrando.")
                break
            if not tasks and not progressed and once:
                break
            if not progressed:
                await asyncio.sleep(poll_seconds)
        if tasks:
            await asyncio.gather(*tasks)
        return 0
    finally:
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        lock.close()


async def _run_with_browser(**options) -> int:
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            async def render_fn(url: str, timeout_s: float) -> RenderResult:
                return await render_page(browser, url, timeout_s=timeout_s)

            return await serve(render_fn=render_fn, **options)
        finally:
            await browser.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Worker de renderização (Playwright).")
    parser.add_argument("--once", action="store_true", help="esvazia a fila e sai")
    parser.add_argument("--max-concurrent", type=int, default=policy.max_concurrent())
    parser.add_argument("--page-timeout", type=int, default=policy.page_timeout_s())
    parser.add_argument("--max-pages", type=int, default=policy.max_pages())
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    options = dict(
        max_concurrent=max(1, min(args.max_concurrent, policy.HARD_MAX_CONCURRENT)),
        page_timeout=max(1, min(args.page_timeout, policy.HARD_PAGE_TIMEOUT_S)),
        max_pages=max(1, min(args.max_pages, policy.HARD_MAX_PAGES)),
        once=args.once,
    )
    try:
        return asyncio.run(_run_with_browser(**options))
    except pymysql.MySQLError as err:
        code = err.args[0] if err.args and isinstance(err.args[0], int) else "?"
        print(f"Banco indisponível ({type(err).__name__} {code}); verifique o acesso e a "
              "tabela da migration 003.")
        return 1
    except ImportError:
        print("Playwright não instalado: pip install -r requirements-render.txt "
              "&& python -m playwright install chromium")
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())

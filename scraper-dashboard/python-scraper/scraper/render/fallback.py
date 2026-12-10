"""Reserva de renderização para quem baixa HTML com httpx (descoberta e aprovação).

`render_if_needed` devolve o HTML original sempre que renderizar não for
necessário ou não der certo: nenhum erro daqui interrompe o fluxo normal.
"""
from collections.abc import Callable

import pymysql

from scraper.render import policy, store

Renderer = Callable[[str], str | None]


def render_via_queue(url: str) -> str | None:
    """Pede ao worker de renderização e espera o resultado (com prazo)."""
    if not store.worker_is_running():
        print(f"Renderização ignorada ({url}): o worker de renderização não está rodando.")
        return None
    request_id = store.enqueue(url)
    result = store.wait_for_result(request_id, policy.client_wait_s())
    if result is None:
        print(f"Renderização sem resposta a tempo ({url}); seguindo sem ela.")
        return None
    if result["status"] != "done" or not result["html"]:
        print(f"Renderização não concluída ({url}): {result['status']} - {result['reason']}")
        return None
    return result["html"]


def render_if_needed(url: str, html: str, *, renderer: Renderer | None = None) -> tuple[str, bool]:
    """(html, renderizado). Só renderiza quando o httpx não bastou."""
    if not policy.needs_rendering(url, html):
        return html, False
    try:
        rendered = (renderer or render_via_queue)(url)
    except (pymysql.MySQLError, OSError) as err:
        print(f"Renderização indisponível ({type(err).__name__}); seguindo sem ela.")
        return html, False
    if not rendered or len(policy.visible_text(rendered)) <= len(policy.visible_text(html)):
        return html, False
    return rendered, True

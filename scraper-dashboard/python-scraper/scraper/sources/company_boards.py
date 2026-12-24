import re
import time
from collections.abc import Callable, Sequence

import httpx

from scraper.config import NORTHEAST_ONLY_BOARDS
from scraper.errors import describe_error, is_transient
from scraper.fetching.job_scope import accepts_brazil
from scraper.normalization.brazil_location import area_from_text

# Cadastro de currículos, não uma vaga aberta
TALENT_POOL = re.compile(r"banco\s+de\s+(talentos|curr[ií]culos)", re.IGNORECASE)


def board_area(source: str, slug: str, location: str) -> list[str]:
    """Estado e cidade da vaga; nos quadros só do Nordeste, "Patos, PB" já é Brasil."""
    return area_from_text(location, in_brazil=slug in NORTHEAST_ONLY_BOARDS.get(source, {}))


def is_remote_in_brazil(location: str, declared_remote: bool = False) -> bool:
    text = location.casefold()
    if "remoto" in text:
        return True
    return (declared_remote or "remot" in text) and accepts_brazil(location)


def board_accepts(source: str, slug: str, title: str, location: str, remote: bool = False) -> bool:
    """Nos quadros de NORTHEAST_ONLY_BOARDS, só vaga aberta no Nordeste ou remota no Brasil."""
    if slug not in NORTHEAST_ONLY_BOARDS.get(source, {}):
        return True
    if TALENT_POOL.search(title):
        return False
    area = board_area(source, slug, location)
    return area[1:2] == ["Nordeste"] or is_remote_in_brazil(location, remote)


def discover_company_boards(
    source: str,
    slugs: Sequence[str],
    search: Callable[[str], dict[str, list[dict]]],
    on_transient: Callable[[str], None] | None = None,
) -> list[dict]:
    """Junta as vagas dos quadros. Falha de rede, 429 ou 5xx num quadro não some:
    vai para `on_transient`, e os outros quadros seguem."""
    jobs = []
    seen_ids: set[tuple[str, str]] = set()
    for index, slug in enumerate(slugs):
        if index:
            time.sleep(0.5)
        try:
            response = search(slug)
        except httpx.HTTPStatusError as err:
            if err.response.status_code == 404:
                print(f"Warning: {source} company board '{slug}' returned 404; skipping.")
            else:
                print(f"Error fetching {source} board '{slug}': {err}")
                if on_transient and is_transient(err):
                    on_transient(f"{source} '{slug}': {describe_error(err)}")
            continue
        except (httpx.RequestError, RuntimeError, ValueError) as err:
            print(f"Error fetching {source} board '{slug}': {err}")
            if on_transient and is_transient(err):
                on_transient(f"{source} '{slug}': {describe_error(err)}")
            continue

        for item in response.get("jobs", []):
            if isinstance(item, dict):
                job_id = (
                    item.get("id")
                    or item.get("jobId")
                    or item.get("_id")
                    or item.get("shortcode")
                )
                if job_id is not None:
                    key = (slug, str(job_id))
                    if key in seen_ids:
                        continue
                    seen_ids.add(key)
                jobs.append({**item, "_board_slug": slug})
    return jobs

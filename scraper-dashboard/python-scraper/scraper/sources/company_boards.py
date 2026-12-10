import time
from collections.abc import Callable, Sequence

import httpx

from scraper.errors import describe_error, is_transient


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

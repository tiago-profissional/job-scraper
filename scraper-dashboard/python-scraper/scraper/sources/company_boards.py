import time
from collections.abc import Callable, Sequence

import httpx


def discover_company_boards(
    source: str,
    slugs: Sequence[str],
    search: Callable[[str], dict[str, list[dict]]],
) -> list[dict]:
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
            continue
        except (httpx.RequestError, RuntimeError, ValueError) as err:
            print(f"Error fetching {source} board '{slug}': {err}")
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

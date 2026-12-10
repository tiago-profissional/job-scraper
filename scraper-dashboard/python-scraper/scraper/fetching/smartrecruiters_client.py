import time

import httpx

from scraper.errors import is_transient

from scraper.fetching.http_client import get_json
from scraper.fetching.job_scope import matches_target_scope

BASE_URL = "https://api.smartrecruiters.com/v1/companies"
PAGE_SIZE = 100


def _location_text(value: object) -> str:
    if isinstance(value, dict):
        return " ".join(str(part) for part in value.values() if part)
    if isinstance(value, list):
        return " ".join(_location_text(item) for item in value)
    return str(value or "")


def _section_text(job_ad: object) -> str:
    if not isinstance(job_ad, dict):
        return ""
    sections = job_ad.get("sections")
    if isinstance(sections, dict):
        values = sections.values()
    elif isinstance(sections, list):
        values = sections
    else:
        return ""

    text = []
    for section in values:
        if isinstance(section, dict):
            text.extend(
                str(section[key])
                for key in ("title", "text", "content")
                if section.get(key)
            )
        elif section:
            text.append(str(section))
    return "\n".join(text)


def search_smartrecruiters_jobs(
    slug: str,
    max_retries: int = 3,
) -> dict[str, list[dict]]:
    jobs = []
    offset = 0
    total_found = 1

    while offset < total_found:
        if offset:
            time.sleep(0.5)
        response = get_json(
            f"{BASE_URL}/{slug}/postings",
            params={"limit": PAGE_SIZE, "offset": offset},
            max_retries=max_retries,
        )
        content = response.get("content", [])
        if not isinstance(content, list):
            raise ValueError(f"Unexpected SmartRecruiters response for company '{slug}'.")

        try:
            total_found = int(response.get("totalFound", len(content)))
        except (TypeError, ValueError):
            total_found = len(content)

        for item in content:
            if not isinstance(item, dict):
                continue
            location = _location_text(item.get("location"))
            if location and not matches_target_scope(location):
                continue

            posting_id = item.get("id")
            if posting_id is None:
                continue
            time.sleep(0.5)
            try:
                details = get_json(
                    f"{BASE_URL}/{slug}/postings/{posting_id}",
                    max_retries=max_retries,
                )
            except httpx.HTTPStatusError as err:
                if err.response.status_code == 404:
                    print(
                        f"Warning: SmartRecruiters posting '{posting_id}' "
                        f"for '{slug}' returned 404."
                    )
                    continue
                print(
                    f"Error fetching SmartRecruiters posting '{posting_id}' "
                    f"for '{slug}': {err}"
                )
                if is_transient(err):
                    raise  # o quadro inteiro será registrado como falha transitória
                continue
            except httpx.RequestError as err:
                print(
                    f"Error fetching SmartRecruiters posting '{posting_id}' "
                    f"for '{slug}': {err}"
                )
                raise  # rede: não vira "quadro sem vagas"

            job_ad = details.get("jobAd") or item.get("jobAd")
            description = _section_text(job_ad)
            if matches_target_scope(location, description):
                jobs.append({**item, **details, "_description": description})

        if not content:
            break
        offset += len(content)

    return {"jobs": jobs}

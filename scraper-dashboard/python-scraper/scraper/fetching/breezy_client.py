from scraper.fetching.http_client import get_json_list
from scraper.fetching.job_scope import matches_target_scope

BASE_URL = "https://{}.breezy.hr/json"


def search_breezy_jobs(slug: str, max_retries: int = 3) -> dict[str, list[dict]]:
    response = get_json_list(BASE_URL.format(slug), max_retries=max_retries)
    jobs = []
    for item in response:
        if not isinstance(item, dict):
            continue
        location = item.get("location") or item.get("locations")
        if not location or matches_target_scope(location):
            jobs.append(item)
    return {"jobs": jobs}

from scraper.fetching.http_client import get_json
from scraper.fetching.job_scope import matches_target_scope

BASE_URL = "https://apply.workable.com/api/v1/widget/accounts"


def search_workable_jobs(slug: str, max_retries: int = 3) -> dict[str, list[dict]]:
    response = get_json(f"{BASE_URL}/{slug}", max_retries=max_retries)
    jobs = response.get("jobs", [])
    if not isinstance(jobs, list):
        raise ValueError(f"Unexpected Workable jobs response for account '{slug}'.")

    filtered_jobs = []
    for item in jobs:
        if not isinstance(item, dict):
            continue
        location = item.get("location")
        description = item.get("description") or item.get("description_plain")
        if matches_target_scope(location, description, item.get("telecommuting")):
            filtered_jobs.append(item)
    return {"jobs": filtered_jobs}

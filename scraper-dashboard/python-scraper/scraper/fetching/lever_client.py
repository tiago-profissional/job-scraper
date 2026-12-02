from scraper.fetching.http_client import get_json_list
from scraper.fetching.job_scope import matches_target_scope

BASE_URL = "https://api.lever.co/v0/postings"


def search_lever_jobs(slug: str, max_retries: int = 3) -> dict[str, list[dict]]:
    response = get_json_list(
        f"{BASE_URL}/{slug}",
        params={"mode": "json"},
        max_retries=max_retries,
    )
    jobs = []
    for item in response:
        if not isinstance(item, dict):
            continue
        categories = item.get("categories")
        categories = categories if isinstance(categories, dict) else {}
        if matches_target_scope(
            categories.get("location"),
            categories.get("allLocations"),
            item.get("descriptionPlain") or item.get("description"),
            item.get("workplaceType"),
        ):
            jobs.append(item)
    return {"jobs": jobs}

import time

from scraper.fetching.http_client import get_json

SEARCH_URL = "https://himalayas.app/jobs/api/search"
MAX_PAGES = 5  # 20 vagas por página; sem chave o limite de uso é menor
PAUSE_SECONDS = 1.0


def search_himalayas_jobs(page: int = 1, country: str = "BR", max_retries: int = 3) -> list[dict]:
    """Uma página de vagas abertas a quem mora em `country`, das mais recentes às mais antigas."""
    if page > 1:
        time.sleep(PAUSE_SECONDS)
    response = get_json(
        SEARCH_URL,
        params={"country": country, "sort": "recent", "page": page},
        max_retries=max_retries,
        timeout=20.0,
    )
    return [job for job in response.get("jobs") or [] if isinstance(job, dict)]

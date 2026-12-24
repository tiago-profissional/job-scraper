from scraper.fetching.http_client import get_json

BASE_URL = "https://jobicy.com/api/jobs"


def search_jobicy_jobs(geo: str = "brazil", count: int = 100, max_retries: int = 3) -> dict:
    """Vagas remotas abertas a quem mora em `geo` (inclui LATAM e "Anywhere")."""
    return get_json(
        BASE_URL,
        params={"geo": geo, "count": count},
        max_retries=max_retries,
        timeout=20.0,
    )

import httpx

from scraper.errors import http_status_is_transient

from scraper.fetching.http_client import post_json
from scraper.settings import get_api_key

BASE_URL = "https://google.serper.dev/search"
DEFAULT_RESULT_LIMIT = 10
MAX_RESULT_LIMIT = 10


class SerperSearchError(RuntimeError):
    transient = False  # True: rede, 429 ou 5xx (vale tentar de novo)


def search_serper(
    query: str,
    *,
    num: int = DEFAULT_RESULT_LIMIT,
    max_retries: int = 2,
) -> list[dict[str, str]]:
    api_key = get_api_key("SERPER_API_KEY")
    if not api_key:
        raise SerperSearchError("SERPER_API_KEY is not configured.")
    if not query.strip():
        raise ValueError("Search query must not be empty.")
    if not 1 <= num <= MAX_RESULT_LIMIT:
        raise ValueError(f"num must be between 1 and {MAX_RESULT_LIMIT}.")

    try:
        response = post_json(
            BASE_URL,
            {"q": query, "num": num},
            headers={"X-API-KEY": api_key},
            max_retries=max_retries,
            timeout=10.0,
        )
    except httpx.HTTPStatusError as err:
        error = SerperSearchError(f"Serper returned HTTP {err.response.status_code}.")
        error.transient = http_status_is_transient(err.response.status_code)
        raise error from None
    except httpx.RequestError:
        error = SerperSearchError("Serper request failed due to a network error.")
        error.transient = True
        raise error from None

    organic = response.get("organic", [])
    if not isinstance(organic, list):
        raise SerperSearchError("Serper returned an unexpected organic results field.")
    return [
        {
            "title": str(item.get("title") or ""),
            "link": str(item.get("link") or ""),
            "snippet": str(item.get("snippet") or ""),
        }
        for item in organic[:num]
        if isinstance(item, dict) and item.get("link")
    ]

"""Issues públicas do GitHub. O GITHUB_TOKEN é opcional e só vai para api.github.com."""
import httpx

from scraper.fetching.http_client import DEFAULT_HEADERS, get_json_list
from scraper.settings import get_api_key

API_URL = "https://api.github.com"
PAGE_SIZE = 100
MAX_PAGES = 3


def github_headers() -> dict[str, str]:
    headers = {**DEFAULT_HEADERS, "Accept": "application/vnd.github+json"}
    token = get_api_key("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _get_page(url: str, params: dict, max_retries: int) -> list[object]:
    headers = github_headers()
    try:
        return get_json_list(url, params=params, headers=headers, max_retries=max_retries)
    except httpx.HTTPStatusError as err:
        # Token vencido ou sem permissão: issues públicas também abrem sem ele
        if "Authorization" not in headers or err.response.status_code not in (401, 403):
            raise
        headers.pop("Authorization")
        return get_json_list(url, params=params, headers=headers, max_retries=max_retries)


def list_open_issues(repo: str, max_retries: int = 3) -> list[dict]:
    """Issues abertas do repositório, sem os pull requests que a mesma API devolve."""
    issues: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        batch = _get_page(
            f"{API_URL}/repos/{repo}/issues",
            {"state": "open", "sort": "created", "direction": "desc",
             "per_page": PAGE_SIZE, "page": page},
            max_retries,
        )
        issues.extend(
            item for item in batch if isinstance(item, dict) and "pull_request" not in item
        )
        if len(batch) < PAGE_SIZE:
            break
    return issues

import time
from datetime import datetime, timedelta, timezone

from scraper.config import QUICKIN_COMPANIES
from scraper.fetching.http_client import get_json
from scraper.fetching.job_scope import MAX_JOB_AGE_DAYS, NORTHEAST_STATES
from scraper.normalization.brazil_location import STATES, state_code

BASE_URL = "https://api.quickin.io/public"
MAX_PAGES = 10  # 30 vagas por página
PAUSE_SECONDS = 0.5


def _in_scope(item: dict) -> bool:
    """Vaga no Nordeste ou remota no Brasil; as empresas também contratam em outros estados."""
    if (item.get("country") or "BR").upper() != "BR":
        return False
    if item.get("workplace_type") == "remote":
        return True
    code = state_code(item.get("region"))
    return code is not None and STATES[code][0] in NORTHEAST_STATES


def search_quickin_jobs(slug: str, max_retries: int = 3) -> dict[str, list[dict]]:
    """Vagas publicadas de uma empresa. Para nas antigas, que a validação recusaria."""
    account_id = QUICKIN_COMPANIES[slug][0]
    oldest = (datetime.now(timezone.utc) - timedelta(days=MAX_JOB_AGE_DAYS)).isoformat()
    jobs: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        if page > 1:
            time.sleep(PAUSE_SECONDS)
        response = get_json(
            f"{BASE_URL}/{account_id}/jobs",
            params={"sort": "-created_at", "page": page},
            max_retries=max_retries,
        )
        batch = [item for item in response.get("docs") or [] if isinstance(item, dict)]
        recent = [item for item in batch if (item.get("created_at") or "") >= oldest]
        jobs.extend(item for item in recent if _in_scope(item))
        if len(recent) < len(batch) or page >= int(response.get("pages") or 1):
            break
    return {"jobs": jobs}

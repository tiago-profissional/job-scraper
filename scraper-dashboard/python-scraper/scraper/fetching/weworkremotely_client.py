import time
import xml.etree.ElementTree as ET

import httpx

from scraper.fetching.http_client import DEFAULT_HEADERS, RETRYABLE_STATUS_CODES

RSS_URL = "https://weworkremotely.com/remote-jobs.rss"  # só o RSS público; nunca as páginas
FIELDS = ("title", "region", "country", "category", "type", "description",
          "pubDate", "expires_at", "guid", "link")


def search_weworkremotely_jobs(max_retries: int = 3) -> list[dict[str, str]]:
    for attempt in range(1, max_retries + 1):
        try:
            response = httpx.get(RSS_URL, headers=DEFAULT_HEADERS, timeout=20.0)
            response.raise_for_status()
            break
        except (httpx.HTTPStatusError, httpx.RequestError) as err:
            status = getattr(getattr(err, "response", None), "status_code", None)
            retryable = isinstance(err, httpx.RequestError) or status in RETRYABLE_STATUS_CODES
            if attempt == max_retries or not retryable:
                raise
            time.sleep(2 ** (attempt - 1))

    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as err:
        raise ValueError("Unexpected We Work Remotely RSS response.") from err
    return [
        {field: (item.findtext(field) or "").strip() for field in FIELDS}
        for item in root.iter("item")
    ]

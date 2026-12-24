from scraper.fetching.http_client import get_json_list

BASE_URL = "https://remoteok.com/api"


def _repair_text(value: object) -> object:
    """A API entrega UTF-8 lido como Latin-1 ("â\\x80\\x94" no lugar de "—")."""
    if not isinstance(value, str):
        return value
    try:
        return value.encode("latin-1").decode("utf-8")
    except UnicodeError:  # o texto já estava certo
        return value


def search_remoteok_jobs(max_retries: int = 3) -> list[dict]:
    """As 100 vagas mais recentes. O primeiro item da lista é o aviso legal, não uma vaga."""
    response = get_json_list(BASE_URL, max_retries=max_retries, timeout=20.0)
    return [
        {key: _repair_text(value) for key, value in item.items()}
        for item in response
        if isinstance(item, dict) and item.get("id") and item.get("position")
    ]

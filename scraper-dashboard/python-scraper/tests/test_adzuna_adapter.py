import httpx
import pytest

import scraper.fetching.adzuna_client as adzuna_client
import scraper.sources.adzuna as adzuna
from scraper.normalization.job_normalizer import normalize_job


def make_item(job_id, title="Desenvolvedor", company="Acme", place="Recife, Pernambuco"):
    return {
        "id": job_id,
        "title": title,
        "company": {"display_name": company},
        "location": {"display_name": place},
        "redirect_url": f"https://www.adzuna.com.br/details/{job_id}",
    }


def test_search_jobs_asks_for_json(monkeypatch):
    sent = {}

    def fake_get(url, **kwargs):
        sent.update(kwargs["headers"])
        return httpx.Response(200, json={"results": []}, request=httpx.Request("GET", url))

    monkeypatch.setenv("ADZUNA_APP_ID", "test-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "test-key")
    monkeypatch.setattr(adzuna_client.httpx, "get", fake_get)

    adzuna_client.search_jobs()

    assert sent["Accept"] == "application/json"


def test_discover_searches_each_northeast_state_with_50_results(monkeypatch):
    calls = []

    def fake_search(**kwargs):
        calls.append(kwargs)
        return {"results": []}

    monkeypatch.setattr(adzuna, "search_jobs", fake_search)

    adzuna.AdzunaAdapter().discover()

    assert [call["where"] for call in calls] == [
        "Alagoas", "Bahia", "Ceará", "Maranhão", "Paraíba",
        "Pernambuco", "Piauí", "Rio Grande do Norte", "Sergipe",
    ]
    assert all(call["results_per_page"] == 50 and call["page"] == 1 for call in calls)


def test_discover_removes_duplicates_across_states(monkeypatch):
    by_state = {
        "Bahia": [make_item("1"), make_item("2", title="  DESENVOLVEDOR ")],
        "Ceará": [make_item("1", title="Outro título"), make_item("3", company="Beta")],
    }
    monkeypatch.setattr(
        adzuna, "search_jobs", lambda **kw: {"results": by_state.get(kw["where"], [])}
    )

    items = adzuna.AdzunaAdapter().discover()

    assert [item["id"] for item in items] == ["1", "3"]


def test_discover_continues_after_error_without_printing_the_url(monkeypatch, capsys):
    def fake_search(**kwargs):
        if kwargs["where"] == "Alagoas":
            raise httpx.ConnectError("https://api.example.com/?app_key=segredo")
        return {"results": [make_item(kwargs["where"], place=kwargs["where"])]}

    monkeypatch.setattr(adzuna, "search_jobs", fake_search)

    items = adzuna.AdzunaAdapter().discover()
    output = capsys.readouterr().out

    assert len(items) == 8
    assert "ConnectError" in output
    assert "segredo" not in output


@pytest.mark.parametrize(
    ("received", "expected", "city"),
    [
        ("Paraiba", "Paraíba", "João Pessoa"),
        ("Piaui", "Piauí", "Teresina"),
        ("Pernambuco", "Pernambuco", "Recife"),
    ],
)
def test_state_is_saved_with_accent(received, expected, city):
    item = make_item("1", place=f"{city}, {received}")
    item["location"]["area"] = ["Brasil", "Nordeste", received, city]

    job = normalize_job(adzuna.AdzunaAdapter().parse(item))

    assert (job.city, job.state) == (city, expected)
    assert job.location == f"{city}, {expected}"
    assert item["location"]["area"][2] == received  # o item original não muda


def test_tracking_and_app_params_are_removed_from_links():
    dirty = (
        "https://www.adzuna.com.br/land/ad/1?se=abc&utm_medium=api"
        "&utm_source=meu-app-id&app_id=meu-app-id&v=9"
    )
    clean = "https://www.adzuna.com.br/land/ad/1?se=abc&v=9"
    item = make_item("1") | {"redirect_url": dirty}
    adapter = adzuna.AdzunaAdapter()

    fetched = adapter.fetch(item)
    job = normalize_job(adapter.parse(fetched))

    assert fetched["redirect_url"] == clean  # vai para o JSON bruto
    assert str(job.source_url) == clean
    assert job.apply_url == clean
    assert "meu-app-id" not in job.model_dump_json()
    assert str(adapter.parse(item).source_url) == clean

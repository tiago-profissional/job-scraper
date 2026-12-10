from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest

import scraper.fetching.adzuna_client as adzuna_client
import scraper.sources.adzuna as adzuna
from scraper.normalization.job_normalizer import normalize_job

STATES = [
    "Alagoas", "Bahia", "Ceará", "Maranhão", "Paraíba",
    "Pernambuco", "Piauí", "Rio Grande do Norte", "Sergipe",
]


@pytest.fixture(autouse=True)
def no_pause_and_no_links_opened(monkeypatch):
    pauses = []
    monkeypatch.setattr(adzuna.time, "sleep", pauses.append)
    with patch("scraper.fetching.http_client.httpx.get", side_effect=AssertionError("abriu link")):
        yield pauses


def make_item(job_id, title=None, company="Acme", state="Pernambuco", city="Recife", age_days=1):
    created = datetime.now(timezone.utc) - timedelta(days=age_days)
    return {
        "id": job_id,
        "title": f"Vendedor {job_id}" if title is None else title,
        "company": {"display_name": company},
        "description": "Atendimento aos clientes da loja, organização do estoque e apoio "
        "ao fechamento de caixa em horário comercial.",
        "location": {
            "display_name": f"{city}, {state}",
            "area": ["Brasil", "Nordeste", state, city],
        },
        "redirect_url": f"https://www.adzuna.com.br/details/{job_id}",
        "created": created.isoformat(),
        "category": {"tag": "sales-jobs", "label": "Sales Jobs"},
    }


def full_page(state, page):
    return {"results": [make_item(f"{STATES.index(state)}{page:03}{n:02}") for n in range(50)]}


def http_error(status):
    request = httpx.Request("GET", "https://api.example.com/?app_key=segredo")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("app_key=segredo", request=request, response=response)


def fake_api(monkeypatch, answer):
    calls = []

    def fake_search(**kwargs):
        calls.append(kwargs)
        return answer(kwargs["where"], kwargs["page"])

    monkeypatch.setattr(adzuna, "search_jobs", fake_search)
    return calls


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


def test_discover_searches_every_state_without_keyword(monkeypatch):
    calls = fake_api(monkeypatch, lambda state, page: {"results": []})

    adzuna.AdzunaAdapter().discover()

    assert [call["where"] for call in calls] == STATES
    for call in calls:
        assert call["what"] == ""
        assert call["results_per_page"] == 50
        assert call["max_days_old"] == 45
        assert call["max_retries"] == 1


def test_discover_alternates_states_and_stops_at_150_calls(
    monkeypatch, no_pause_and_no_links_opened
):
    calls = fake_api(monkeypatch, full_page)

    items = adzuna.AdzunaAdapter().discover(max_jobs=100_000)

    assert len(calls) == 150
    assert [(c["where"], c["page"]) for c in calls[:10]] == [
        *((state, 1) for state in STATES),
        ("Alagoas", 2),
    ]
    assert len(items) == 150 * 50
    assert no_pause_and_no_links_opened == [3] * 149


def test_discover_stops_at_5000_jobs(monkeypatch):
    calls = fake_api(monkeypatch, full_page)

    items = adzuna.AdzunaAdapter().discover()

    assert len(items) == 5000
    assert len(calls) == 100


@pytest.mark.parametrize("status", [429, 403])
def test_discover_keeps_results_and_stops_when_refused(monkeypatch, capsys, status):
    def answer(state, page):
        if state == "Ceará":
            raise http_error(status)
        return {"results": [make_item(str(STATES.index(state)))]}

    calls = fake_api(monkeypatch, answer)

    items = adzuna.AdzunaAdapter().discover()

    assert [item["id"] for item in items] == ["0", "1"]
    assert len(calls) == 3
    assert "segredo" not in capsys.readouterr().out


def test_discover_gives_up_on_a_state_after_six_server_errors(monkeypatch, capsys):
    def answer(state, page):
        if state == "Alagoas":
            raise http_error(503)
        return {"results": [make_item(str(STATES.index(state)))]}

    calls = fake_api(monkeypatch, answer)

    items = adzuna.AdzunaAdapter().discover()

    assert len(items) == 8
    assert [c["where"] for c in calls].count("Alagoas") == 6
    output = capsys.readouterr().out
    assert "HTTPStatusError" in output
    assert "segredo" not in output


def test_discover_keeps_only_complete_recent_unique_northeast_jobs(monkeypatch):
    results = [
        make_item("1", title="Enfermeiro"),
        make_item("1", title="Mesmo link"),
        make_item("2", title="  ENFERMEIRO "),  # mesmo título + empresa + cidade
        make_item("3", title="Enfermeiro", city="Olinda"),
        make_item("4", title=""),
        make_item("5", company=""),
        make_item("6") | {"description": "curta"},
        make_item("7", state="São Paulo", city="Santos"),
        make_item("8", age_days=46),
    ]
    fake_api(monkeypatch, lambda state, page: {"results": results if state == "Bahia" else []})

    items = adzuna.AdzunaAdapter().discover()

    assert [item["id"] for item in items] == ["1", "3"]


@pytest.mark.parametrize(
    ("category", "area"),
    [
        ({"tag": "it-jobs"}, "Tecnologia"),
        ({"tag": "healthcare-nursing-jobs"}, "Saúde"),
        ({"tag": "sales-jobs"}, "Vendas"),
        ({"tag": "admin-jobs"}, "Administrativo"),
    ],
)
def test_area_comes_from_adzuna_category(category, area):
    # o título diz outra coisa: a categoria da Adzuna tem prioridade
    item = make_item("1", title="Motorista de Caminhão") | {"category": category}

    job = normalize_job(adzuna.AdzunaAdapter().parse(item))

    assert job.category == area


@pytest.mark.parametrize(
    "category",
    [{"tag": "unknown"}, {"tag": "other-general-jobs"}, {"tag": "categoria-nova"}, {}, None],
)
def test_area_comes_from_title_when_adzuna_does_not_inform_it(category):
    adapter = adzuna.AdzunaAdapter()
    known = make_item("1", title="Motorista de Caminhão") | {"category": category}
    unknown = make_item("2", title="Assistente de Operações") | {"category": category}

    assert adapter.parse(known).category == "Logística"
    assert adapter.parse(unknown).category == "Outros"


@pytest.mark.parametrize(
    ("received", "expected", "city"),
    [
        ("Paraiba", "Paraíba", "João Pessoa"),
        ("Piaui", "Piauí", "Teresina"),
        ("Pernambuco", "Pernambuco", "Recife"),
    ],
)
def test_state_is_saved_with_accent(received, expected, city):
    item = make_item("1", state=received, city=city)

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


def test_discover_recovers_a_state_that_failed_a_few_times(monkeypatch):
    attempts = []

    def answer(state, page):
        if state != "Bahia":
            return {"results": []}
        attempts.append(page)
        if len(attempts) <= 3:
            raise http_error(503)
        return {"results": [make_item("1")]}

    fake_api(monkeypatch, answer)

    items = adzuna.AdzunaAdapter().discover()

    assert attempts == [1, 1, 1, 1]
    assert [item["id"] for item in items] == ["1"]


# ---------- limite de chamadas configurável (ADZUNA_MAX_CALLS) ----------

@pytest.mark.parametrize("value,expected", [
    (None, 150), ("", 150), ("70", 70), ("150", 150), ("999", 150),
    ("9", 9), ("8", 9), ("0", 9), ("abc", 150), ("-5", 150), ("7.5", 150),
])
def test_max_calls_comes_from_the_environment_within_safe_bounds(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("ADZUNA_MAX_CALLS", raising=False)
    else:
        monkeypatch.setenv("ADZUNA_MAX_CALLS", value)

    assert adzuna.configured_max_calls() == expected


def test_70_calls_per_run_still_search_every_state_evenly(monkeypatch):
    monkeypatch.setenv("ADZUNA_MAX_CALLS", "70")
    calls = fake_api(monkeypatch, full_page)

    items = adzuna.AdzunaAdapter().discover(max_jobs=100_000)

    assert len(calls) == 70 and len(items) == 70 * 50
    per_state = {state: sum(1 for call in calls if call["where"] == state) for state in STATES}
    assert set(per_state) == set(STATES)  # nenhum estado ficou de fora
    assert max(per_state.values()) - min(per_state.values()) <= 1  # e a divisão é igual
    assert sum(per_state.values()) == 70


def test_the_smallest_allowed_limit_is_one_pass_over_all_states(monkeypatch):
    monkeypatch.setenv("ADZUNA_MAX_CALLS", "1")
    calls = fake_api(monkeypatch, full_page)

    adzuna.AdzunaAdapter().discover(max_jobs=100_000)

    assert [call["where"] for call in calls] == STATES


def test_an_explicit_argument_still_wins_over_the_environment(monkeypatch):
    monkeypatch.setenv("ADZUNA_MAX_CALLS", "70")
    calls = fake_api(monkeypatch, full_page)

    adzuna.AdzunaAdapter().discover(max_jobs=100_000, max_calls=20)

    assert len(calls) == 20

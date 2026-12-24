"""Fase 2: erro de rede, timeout, 429 e 5xx não podem virar "sucesso com 0 vagas"."""
import functools

import httpx
import pytest

import main as main_module
from scraper import pipeline
from scraper.errors import TransientSourceError
from scraper.fetching.serper_client import SerperSearchError
from scraper.sources.adzuna import AdzunaAdapter
from scraper.sources.arbeitnow import ArbeitnowAdapter
from scraper.sources.ashby import AshbyAdapter
from scraper.sources.ats_discovery import AtsDiscoveryAdapter
from scraper.sources.base import JobSourceAdapter
from scraper.sources.breezy import BreezyAdapter
from scraper.sources.github_vagas import GithubVagasAdapter
from scraper.sources.greenhouse import GreenhouseAdapter
from scraper.sources.himalayas import HimalayasAdapter
from scraper.sources.jobicy import JobicyAdapter
from scraper.sources.jooble import JoobleAdapter
from scraper.sources.lever import LeverAdapter
from scraper.sources.loopcv import LoopCVAdapter
from scraper.sources.quickin import QuickinAdapter
from scraper.sources.remoteok import RemoteOkAdapter
from scraper.sources.remotive import RemotiveAdapter
from scraper.sources.serpapi import SerpApiAdapter
from scraper.sources.smartrecruiters import SmartRecruitersAdapter
from scraper.sources.theirstack import TheirStackAdapter
from scraper.sources.weworkremotely import WeWorkRemotelyAdapter
from scraper.sources.workable import WorkableAdapter

SECRET = "CHAVE-SECRETA-123"
ENV = {
    "JOOBLE_API_KEY": SECRET, "SERPAPI_API_KEY": SECRET, "THEIRSTACK_API_KEY": SECRET,
    "LOOPCV_API_KEY": SECRET, "LOOPCV_LOOP_ID": "loop1", "ADZUNA_APP_ID": "id1", "ADZUNA_APP_KEY": SECRET,
}
FETCHING_ADAPTERS = [
    RemotiveAdapter, ArbeitnowAdapter, LoopCVAdapter, TheirStackAdapter, JoobleAdapter, SerpApiAdapter,
    AdzunaAdapter, GreenhouseAdapter, LeverAdapter, AshbyAdapter, WorkableAdapter,
    SmartRecruitersAdapter, BreezyAdapter, GithubVagasAdapter, JobicyAdapter, RemoteOkAdapter,
    HimalayasAdapter, WeWorkRemotelyAdapter, QuickinAdapter,
]


def failing(error):
    """Substitui httpx.get/post: toda requisição falha do mesmo jeito."""
    request = httpx.Request("GET", f"https://api.example.test/jobs?api_key={SECRET}")

    def respond(*args, **kwargs):
        if isinstance(error, int):
            return httpx.Response(error, request=request, json={"error": "x"})
        raise error

    return respond


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def break_network(monkeypatch, error):
    monkeypatch.setattr(httpx, "get", failing(error))
    monkeypatch.setattr(httpx, "post", failing(error))


TRANSIENT_FAILURES = {
    "conexao": httpx.ConnectError("sem rede"),
    "timeout": httpx.ReadTimeout("lento"),
    "http_503": 503,
    "http_502": 502,
    "http_429": 429,
}


@pytest.mark.parametrize("adapter_class", FETCHING_ADAPTERS, ids=lambda c: c.source_slug)
@pytest.mark.parametrize("failure", list(TRANSIENT_FAILURES), ids=str)
def test_network_failure_is_recorded_not_swallowed(monkeypatch, capsys, adapter_class, failure):
    break_network(monkeypatch, TRANSIENT_FAILURES[failure])
    adapter = adapter_class()

    assert adapter.discover() == []  # nada a coletar, mas...
    assert adapter.transient_errors, f"{adapter_class.source_slug}: o erro foi engolido"
    assert SECRET not in " ".join(adapter.transient_errors)


@pytest.mark.parametrize("adapter_class", FETCHING_ADAPTERS, ids=lambda c: c.source_slug)
@pytest.mark.parametrize("status", [400, 401])
def test_permanent_failure_is_not_marked_transient(monkeypatch, adapter_class, status):
    break_network(monkeypatch, status)
    adapter = adapter_class()

    adapter.discover()
    assert adapter.transient_errors == []


def test_healthy_source_records_nothing(monkeypatch):
    class Ok:
        def raise_for_status(self): pass
        def json(self): return {"jobs": []}

    monkeypatch.setattr(httpx, "get", lambda *a, **k: Ok())
    adapter = RemotiveAdapter()
    assert adapter.discover() == [] and adapter.transient_errors == []


def test_one_failing_board_does_not_hide_the_others(monkeypatch):
    from scraper.sources.company_boards import discover_company_boards

    def search(slug):
        if slug == "b":
            raise httpx.ConnectError("sem rede")
        return {"jobs": [{"id": slug, "title": f"vaga {slug}"}]}

    errors = []
    jobs = discover_company_boards("lever", ["a", "b", "c"], search, on_transient=errors.append)

    assert [job["id"] for job in jobs] == ["a", "c"]
    assert errors == ["lever 'b': ConnectError"]


def test_smartrecruiters_posting_network_error_is_not_hidden(monkeypatch):
    from scraper.fetching import smartrecruiters_client as client

    calls = {"n": 0}

    def fake_get_json(url, **kwargs):
        calls["n"] += 1
        if "/postings/" in url:
            raise httpx.ConnectError("sem rede")
        return {"content": [{"id": "1", "location": {"city": "Fortaleza", "region": "CE", "country": "br"}}], "totalFound": 1}

    monkeypatch.setattr(client, "get_json", fake_get_json)
    with pytest.raises(httpx.ConnectError):
        client.search_smartrecruiters_jobs("empresa")


# ---------- clientes: o tipo do erro ----------

@pytest.mark.parametrize("module,function,args", [
    ("jooble_client", "search_jooble_jobs", ("dev", "Brasil")),
    ("serpapi_client", "search_google_jobs", ("dev",)),
    ("theirstack_client", "search_theirstack_jobs", ()),
])
def test_wrapped_client_errors_keep_the_transient_type(monkeypatch, module, function, args):
    import importlib

    client = importlib.import_module(f"scraper.fetching.{module}")
    for error, expected in ((httpx.ConnectError("x"), TransientSourceError), (503, TransientSourceError),
                            (429, TransientSourceError), (401, RuntimeError), (404, RuntimeError)):
        break_network(monkeypatch, error)
        with pytest.raises(RuntimeError) as raised:
            getattr(client, function)(*args)
        assert isinstance(raised.value, TransientSourceError) is (expected is TransientSourceError)
        assert SECRET not in str(raised.value)


def test_serper_errors_carry_the_transient_flag(monkeypatch):
    from scraper.errors import is_transient
    from scraper.fetching.serper_client import search_serper

    monkeypatch.setenv("SERPER_API_KEY", SECRET)
    for error, transient in ((httpx.ConnectError("x"), True), (503, True), (429, True), (401, False), (400, False)):
        break_network(monkeypatch, error)
        with pytest.raises(SerperSearchError) as raised:
            search_serper("site:lever.co dev")
        assert is_transient(raised.value) is transient


# ---------- descoberta de ATS ----------

def test_discovery_search_failure_is_recorded(monkeypatch):
    monkeypatch.setattr("scraper.sources.ats_discovery.get_api_key", lambda name: "k")
    for name in ("get_blocked_url_hashes", "get_existing_job_url_hashes", "get_approved_signatures"):
        monkeypatch.setattr(f"scraper.sources.ats_discovery.{name}", lambda: set())

    def serper(*args, **kwargs):
        error = SerperSearchError("Serper request failed due to a network error.")
        error.transient = True
        raise error

    monkeypatch.setattr("scraper.sources.ats_discovery.search_serper", serper)
    adapter = AtsDiscoveryAdapter()
    assert adapter.discover() == []
    assert adapter.transient_errors == ["ats_discovery busca: SerperSearchError"]


def test_discovery_page_network_error_is_recorded_but_404_is_not(monkeypatch):
    monkeypatch.setattr("scraper.sources.ats_discovery.upsert_url_status", lambda *a, **k: None)
    url = "https://jobs.lever.co/acme/1"

    def fetch_raising(error):
        def fetch_html(*args, **kwargs):
            if isinstance(error, int):
                request = httpx.Request("GET", url)
                raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(error, request=request))
            raise error
        return fetch_html

    for error, expected in ((httpx.ConnectError("x"), 1), (503, 1), (404, 0), (410, 0)):
        monkeypatch.setattr("scraper.sources.ats_discovery.fetch_html", fetch_raising(error))
        adapter = AtsDiscoveryAdapter()
        with pytest.raises(Exception):
            adapter.fetch({"url": url})
        assert len(adapter.transient_errors) == expected, error


def test_discovery_gemini_transient_failure_is_recorded(monkeypatch):
    from scraper.enrichment.gemini_client import GeminiStructuredOutputError

    def extract(*args, **kwargs):
        raise GeminiStructuredOutputError("falhou") from httpx.ReadTimeout("lento")

    monkeypatch.setattr("scraper.sources.ats_discovery.extract_job_from_html", extract)
    adapter = AtsDiscoveryAdapter()
    with pytest.raises(Exception):
        adapter.parse({"url": "https://jobs.lever.co/acme/1", "html": "<p>x</p>"})
    assert adapter.transient_errors == ["ats_discovery IA: ReadTimeout"]


# ---------- pipeline e main ----------

class FlakyAdapter(JobSourceAdapter):
    source_slug = "remotive"

    def discover(self):
        self.record_transient_error("remotive: ConnectError")
        return []


def test_process_source_reports_the_transient_failure(db, tmp_path):
    result = pipeline.process_source(FlakyAdapter(), pipeline.UrlFilters(), None, raw_path=tmp_path / "raw.json")

    assert result.found == 0 and result.transient_errors == ["remotive: ConnectError"]


def test_main_keeps_going_when_a_source_crashes_or_fails(db, tmp_path, monkeypatch, capsys):
    class Crashing(JobSourceAdapter):
        source_slug = "arbeitnow"

        def discover(self):
            raise RuntimeError(f"explodiu com {SECRET}")

    from test_idempotent_collection import FakeAdapter, make_items

    monkeypatch.setenv("GEMINI_API_KEY", SECRET)
    monkeypatch.setattr(main_module, "PROCESSED_JOBS_PATH", tmp_path / "processed.json")
    monkeypatch.setattr(main_module, "process_source", functools.partial(pipeline.process_source, raw_path=tmp_path / "raw.json"))
    monkeypatch.setattr(main_module, "verify_jobs", lambda: 0)
    monkeypatch.setattr(pipeline, "validate_job", lambda *a, **k: [])
    monkeypatch.setattr("scraper.sources.ats_discovery.get_api_key", lambda name: None)
    monkeypatch.setattr(main_module, "build_adapters",
                        lambda: [Crashing(), FlakyAdapter(), FakeAdapter(make_items(2)), AtsDiscoveryAdapter()])

    assert main_module.main() == 0
    out = capsys.readouterr().out
    with db.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM jobs")
        assert cursor.fetchone()[0] == 2  # a fonte saudável gravou
    assert "Fontes com falha" in out and "arbeitnow" in out and "remotive" in out
    assert SECRET not in out

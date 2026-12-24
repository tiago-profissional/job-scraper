"""Fontes novas (GitHub, Jobicy, Remote OK, Himalayas, We Work Remotely e Quickin), sem rede."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from scraper import pipeline
from scraper.fetching import github_client, quickin_client, remoteok_client, weworkremotely_client
from scraper.fetching.http_client import hash_url
from scraper.fetching.job_scope import FEED_SOURCE_MAX_STALE_DAYS, accepts_brazil
from scraper.normalization.brazil_location import area_from_text, clean_city, location_area, state_code
from scraper.normalization.job_normalizer import normalize_job
from scraper.sources import github_vagas, greenhouse, lever, himalayas, jobicy, quickin, remoteok, weworkremotely
from scraper.storage import mysql_store
from scraper.validation import job_validator
from scraper.validation.job_validator import validate_job
from scraper.verification.verify_jobs import verify_jobs

NOW = datetime.now(timezone.utc)
YESTERDAY = NOW - timedelta(days=1)
TEXT = "Requisitos: experiência com atendimento ao público e boa comunicação. " * 6


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("o teste tentou acessar a rede")

    monkeypatch.setattr(httpx, "get", no_network)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def published(adapter, item):
    """O item passa pelo mesmo caminho do pipeline e é aceito sem abrir a página."""
    job = normalize_job(adapter.parse(adapter.fetch(item)))
    assert validate_job(job) == []
    return job


# ---------- local ----------

@pytest.mark.parametrize("text, code", [
    ("CE", "CE"), ("ceara", "CE"), ("PERNAMBUCO", "PE"), ("maranhão", "MA"), ("Ba", "BA"),
    ("Brasil", None), ("", None), (None, None),
])
def test_state_code(text, code):
    assert state_code(text) == code


@pytest.mark.parametrize("text, city", [
    ("FORTALEZA - CE", "Fortaleza"), ("Linhares/ES", "Linhares"), ("São Luis", "São Luís"),
    ("SIMÕES FILHO", "Simões Filho"), ("LAURO DE FREITAS", "Lauro de Freitas"), ("Picos", "Picos"),
])
def test_clean_city(text, city):
    assert clean_city(text) == city


@pytest.mark.parametrize(
    "text, in_brazil, state, city",
    [
        ("Joao Pessoa, Paraiba, Brasil", False, "Paraíba", "João Pessoa"),
        ("Lauro De Freitas, Bahia, Brasil", False, "Bahia", "Lauro de Freitas"),
        ("Brazil - Salvador/BA", False, "Bahia", "Salvador"),
        ("Belo Horizonte, MG; Recife, PE", False, "Pernambuco", "Recife"),
        ("São Paulo ou Fortaleza", False, "Ceará", "Fortaleza"),
        (", Alagoas, Brasil; Acre, Brasil", False, "Alagoas", None),
        ("Patos, PB", True, "Paraíba", "Patos"),
        ("Patos, PB", False, None, None),
        ("Boston, MA", False, None, None),
        ("Remoto", True, None, None),
        ("Brazil", True, None, None),
        (None, False, None, None),
    ],
)
def test_area_from_text(text, in_brazil, state, city):
    area = area_from_text(text, in_brazil)
    assert (area[2] if area else None) == state
    assert (area[3] if len(area) > 3 else None) == city


def test_northeast_only_boards_keep_the_northeast_and_remote_jobs(monkeypatch):
    def job(number, title, place):
        return {"id": number, "title": title, "location": {"name": place}, "content": "Vaga",
                "company_name": "Stone - Linkedin", "_board_slug": "stone",
                "absolute_url": f"https://job-boards.greenhouse.io/stone/jobs/{number}"}

    found = [
        job(1, "Executivo Comercial", "Teresina, Piaui, Brasil"),
        job(2, "Executivo Comercial", "Campinas, Sao Paulo, Brasil"),
        job(3, "Engenheiro de Software", "Remoto"),
        job(4, "[Banco de Talentos] Executivo", "Recife, Pernambuco, Brasil"),
        job(5, "Sales", "Remote - Germany"),
    ]
    monkeypatch.setattr(greenhouse, "GREENHOUSE_BOARD_SLUGS", ["stone"])
    monkeypatch.setattr(greenhouse, "search_greenhouse_jobs", lambda slug: {"jobs": found})
    adapter = greenhouse.GreenhouseAdapter()

    jobs = [normalize_job(adapter.parse(item)) for item in adapter.discover()]

    assert [(j.external_id, j.company, j.city, j.state) for j in jobs] == [
        ("stone:1", "Stone", "Teresina", "Piauí"),
        ("stone:3", "Stone", None, None),
    ]
    assert jobs[1].work_mode.value == "remote"


def test_board_with_its_own_site_keeps_the_greenhouse_address():
    job = greenhouse.GreenhouseAdapter().parse({
        "id": 9, "title": "Vendas", "_board_slug": "sumup", "content": "Vaga",
        "location": {"name": "Salvador, Bahia, Brazil"},
        "absolute_url": "https://sumup.com/careers/positions/9?gh_jid=9",
    })
    assert str(job.source_url) == "https://job-boards.greenhouse.io/sumup/jobs/9"


@pytest.mark.parametrize("board, opens_the_page", [("stone", False), ("quintoandar", True)])
def test_only_northeast_boards_skip_the_page_check(monkeypatch, board, opens_the_page):
    opened = []
    monkeypatch.setattr(
        job_validator, "check_url_alive", lambda url, **kw: (opened.append(url), (True, ""))[1]
    )
    url = f"https://job-boards.greenhouse.io/{board}/jobs/1"
    job = normalize_job(greenhouse.GreenhouseAdapter().parse({
        "id": 1, "title": "Executivo Comercial", "_board_slug": board, "absolute_url": url,
        "content": "Vaga presencial para atender clientes da empresa na cidade. " * 5,
        "location": {"name": "Recife, Pernambuco, Brasil"},
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }))

    assert validate_job(job) == []
    assert bool(opened) is opens_the_page
    if not opens_the_page:
        # Vaga rejeitada no painel continua fora
        assert validate_job(job, blocked_hashes={hash_url(url)}) == ["blocked_url_hash"]


def test_lever_northeast_only_board(monkeypatch):
    def job(number, place, workplace):
        return {"id": str(number), "text": "Developer", "categories": {"location": place},
                "workplaceType": workplace, "descriptionPlain": "Vaga"}

    found = [job(1, "Brazil", "remote"), job(2, "London", "remote"), job(3, "Campinas, SP", "hybrid")]
    monkeypatch.setattr(lever, "ATS_COMPANIES", {"lever": ["ciandt"]})
    monkeypatch.setattr(lever, "search_lever_jobs", lambda slug: {"jobs": found})
    adapter = lever.LeverAdapter()

    jobs = [adapter.parse(item) for item in adapter.discover()]

    assert [(job.external_id, job.company) for job in jobs] == [("ciandt:1", "CI&T")]


def test_location_area_handles_bad_source_data():
    assert location_area("CE", "SOBRAL") == ["Brasil", "Nordeste", "Ceará", "Sobral"]
    assert location_area("PE", "PERNAMBUCO - PE") == ["Brasil", "Nordeste", "Pernambuco"]
    assert location_area("PE", "Fortaleza")[2:] == ["Ceará", "Fortaleza"]  # estado errado na fonte
    assert location_area("SP", "Global") == ["Brasil", "Sudeste", "São Paulo"]
    assert location_area(None, "Cidade qualquer") == []


@pytest.mark.parametrize("location, expected", [
    ("Brazil", True), ("LATAM,  Canada", True), ("Worldwide", True), ("All Locations", True),
    ("Anywhere in the World", True), ("Anywhere", True), ("🇦🇷 Argentina, 🇧🇷 Brazil", True),
    ("Anywhere in PT, MT, CT, ET in the United States", False), ("US Only", False),
    ("North America", False), ("Europe", False), ("", False), (None, False),
])
def test_accepts_brazil(location, expected):
    assert accepts_brazil(location) is expected


# ---------- GitHub ----------

def issue(title="[Recife - Híbrido] Dev Python Jr. na ACME", body=None, **extra):
    return {
        "number": 7, "title": title, "state": "open", "created_at": YESTERDAY.isoformat(),
        "html_url": "https://github.com/backend-br/vagas/issues/7", "labels": [{"name": "PJ"}],
        "user": {"login": "alguem"},
        "body": body if body is not None else (
            "### Site da empresa\n\nhttps://acme.test\n\n"
            f"### Descrição da vaga\n\n**Buscamos** dev com <3 anos. {TEXT}\n\n"
            "### Benefícios\n\n_No response_\n\n"
            "### Como se candidatar\n\nhttps://acme.test/vagas/dev/**\n\n"
            "### Confirmações\n\n- [x] Esta issue contém uma única vaga."
        ),
        **extra,
    }


def discover_issues(monkeypatch, *issues):
    monkeypatch.setattr(github_vagas, "REPOSITORIES", ("backend-br/vagas",))
    monkeypatch.setattr(github_vagas, "list_open_issues", lambda repo: list(issues))
    return github_vagas.GithubVagasAdapter().discover()


def test_github_issue_becomes_a_job(monkeypatch):
    (item,) = discover_issues(monkeypatch, issue())
    assert "user" not in item  # o JSON bruto não guarda o perfil de quem publicou
    monkeypatch.setattr(job_validator, "check_url_alive", lambda *a, **k: (True, ""))

    job = published(github_vagas.GithubVagasAdapter(), item)

    assert (job.title, job.company) == ("Dev Python Jr.", "ACME")
    assert (job.city, job.state, job.work_mode.value) == ("Recife", "Pernambuco", "hybrid")
    assert job.apply_url == "https://acme.test/vagas/dev/"  # não é o site da empresa
    assert job.external_id == "backend-br/vagas#7"
    assert "com <3 anos" in job.description
    assert "No response" not in job.description and "única vaga" not in job.description


@pytest.mark.parametrize("title, place, role, company", [
    ("[Remoto] Desenvolvedor Fullstack Pleno - Java & Angular - DB1", "Remoto",
     "Desenvolvedor Fullstack Pleno - Java & Angular", "DB1"),
    ("[Híbrido em SP] Fullstack Python/React & IA na Evertec 🧡", "Híbrido em SP",
     "Fullstack Python/React & IA", "Evertec"),
    ("[Remoto] Back-end Node.js (Strider)", "Remoto", "Back-end Node.js", "Strider"),
    ("[Remoto] Full-stack Engineer (Net+React)", "Remoto", "Full-stack Engineer (Net+React)", ""),
    ("CTO (Equity) na Belluarah", "", "CTO (Equity)", "Belluarah"),
    ("Dev Java - Pleno", "", "Dev Java - Pleno", ""),
])
def test_github_title(title, place, role, company):
    body = "https://app.onstrider.com/r/x"
    assert github_vagas._split_title(title, body) == (place, role, company)


@pytest.mark.parametrize("place, expected", [
    ("Valinhos/SP", ["São Paulo", "Valinhos"]), ("São Paulo - SP", ["São Paulo", "São Paulo"]),
    ("Híbrido / São Paulo, Brasil", ["São Paulo", "São Paulo"]), ("Híbrido em SP", ["São Paulo"]),
    ("Remoto", []), ("Nova Lima, Brasil", []),
])
def test_github_location(place, expected):
    assert github_vagas._area(place)[2:] == expected


def test_github_skips_what_is_not_an_open_job(monkeypatch):
    only_email = "## Como se candidatar\n\nEnvie para vagas@acme.test\n"
    expired = f"### Válida até\n\n2020-01-01\n\n### Como se candidatar\n\nhttps://acme.test/v\n"
    assert discover_issues(
        monkeypatch,
        issue("[PT-BR] - Regras para divulgação de vagas."),
        issue("[Cidade do México, México] Engineer na Google"),
        issue(body="Site: https://acme.test\n" + only_email),
        issue(body=expired),
        issue(state="closed"),
    ) == []


def test_github_client_ignores_pull_requests_and_survives_a_bad_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "token-vencido")
    calls = []

    def fake_get(url, *, params, headers, timeout):
        calls.append((url, "Authorization" in headers))
        request = httpx.Request("GET", url)
        if "Authorization" in headers:
            return httpx.Response(401, request=request)
        return httpx.Response(200, request=request, json=[issue(), issue(pull_request={})])

    monkeypatch.setattr(httpx, "get", fake_get)

    assert len(github_client.list_open_issues("backend-br/vagas")) == 1
    assert calls == [("https://api.github.com/repos/backend-br/vagas/issues", True),
                     ("https://api.github.com/repos/backend-br/vagas/issues", False)]


# ---------- Jobicy, Remote OK, Himalayas e We Work Remotely ----------

def test_jobicy(monkeypatch):
    item = {
        "id": 1, "url": "https://jobicy.com/jobs/1-dev", "jobTitle": "Backend Developer",
        "companyName": "ACME", "jobDescription": f"<p>{TEXT} hybrid cloud</p>",
        "jobGeo": "LATAM,  Canada", "jobTypeSlugs": ["full-time"], "pubDate": YESTERDAY.isoformat(),
    }
    monkeypatch.setattr(jobicy, "search_jobicy_jobs", lambda: {"jobs": [item]})
    adapter = jobicy.JobicyAdapter()

    job = published(adapter, adapter.discover()[0])

    assert job.work_mode.value == "remote"  # "hybrid cloud" no texto não muda a modalidade
    assert job.employment_type.value == "full_time"
    assert job.apply_url == "https://jobicy.com/jobs/1-dev"


def test_remoteok_skips_the_legal_notice_and_closed_regions(monkeypatch):
    def entry(job_id, location):
        return {"id": job_id, "position": "Account Manager", "company": "ACME", "location": location,
                "description": "RevX \u00e2\x80\x94 " + "Great remote role. " * 20, "date": YESTERDAY.isoformat(),
                "url": f"https://remoteOK.com/remote-jobs/{job_id}"}

    response = [{"legal": "link back"}, entry("1", "Brazil"), entry("2", "US Only"), entry("3", "")]
    monkeypatch.setattr(remoteok_client, "get_json_list", lambda *a, **k: response)
    adapter = remoteok.RemoteOkAdapter()

    items = adapter.discover()
    job = published(adapter, items[0])

    assert [item["id"] for item in items] == ["1"]
    assert job.description.startswith("RevX — Great")  # acentuação da API corrigida


def himalayas_job(name, **extra):
    guid = f"https://himalayas.app/companies/acme/jobs/{name}"
    return {"guid": guid, "applicationLink": guid + "?utm_source=api", "title": "Support Engineer",
            "companyName": "ACME", "description": f"<p>{TEXT}</p>", "employmentType": "Contractor",
            "locationRestrictions": ["Brazil"], "pubDate": YESTERDAY.timestamp(),
            "expiryDate": (NOW + timedelta(days=9)).timestamp(), **extra}


def test_himalayas_pages_and_keeps_the_application_link(monkeypatch):
    pages = {
        1: [himalayas_job("a"), himalayas_job("velha", expiryDate=YESTERDAY.timestamp())],
        2: [himalayas_job("a"), himalayas_job("b", locationRestrictions=[])],
    }
    monkeypatch.setattr(himalayas, "search_himalayas_jobs", lambda page: pages.get(page, []))
    adapter = himalayas.HimalayasAdapter()

    items = adapter.discover()
    job = published(adapter, items[0])

    assert [item["guid"][-1] for item in items] == ["a", "b"]
    assert job.apply_url == "https://himalayas.app/companies/acme/jobs/a?utm_source=api"
    assert job.external_id == "acme/jobs/a" and job.employment_type.value == "contract"


def test_himalayas_keeps_the_pages_received_before_a_failure(monkeypatch):
    def search(page):
        if page == 2:
            raise httpx.ReadTimeout("lento")
        return [himalayas_job("a")]

    monkeypatch.setattr(himalayas, "search_himalayas_jobs", search)
    adapter = himalayas.HimalayasAdapter()

    assert len(adapter.discover()) == 1
    assert adapter.transient_errors == ["himalayas: ReadTimeout"]


def rss_item(slug, title="ACME: Motion Designer", region="Anywhere in the World", country="", days=9):
    url = f"https://weworkremotely.com/remote-jobs/{slug}"
    date = "%a, %d %b %Y %H:%M:%S +0000"
    return (
        f"<item><title>{title}</title><region>{region}</region><country>{country}</country>"
        f"<type>Contract</type><description>&lt;p&gt;{TEXT}&lt;/p&gt;</description>"
        f"<pubDate>{YESTERDAY.strftime(date)}</pubDate>"
        f"<expires_at>{(NOW + timedelta(days=days)).strftime(date)}</expires_at>"
        f"<guid>{url}</guid><link>{url}?utm_source=rss</link></item>"
    )


def test_weworkremotely_reads_only_the_rss(monkeypatch):
    feed = "<rss><channel>" + "".join([
        rss_item("ok"), rss_item("br", country="🇦🇷 Argentina, 🇧🇷 Brazil"),
        rss_item("us", region="USA Only"), rss_item("ca", country="🇨🇦 Canada"),
        rss_item("titulo", title="ACME: Support Representative (US-REMOTE)"), rss_item("velha", days=-1),
    ]) + "</channel></rss>"
    urls = []

    def fake_get(url, **kwargs):
        urls.append(url)
        return httpx.Response(200, content=feed.encode(), request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    adapter = weworkremotely.WeWorkRemotelyAdapter()
    items = adapter.discover()
    job = published(adapter, items[0])

    assert [item["guid"].rsplit("/", 1)[1] for item in items] == ["ok", "br"]
    assert (job.company, job.title, job.external_id) == ("ACME", "Motion Designer", "ok")
    assert urls == [weworkremotely_client.RSS_URL]


# ---------- Quickin ----------

def quickin_job(job_id, region="CE", city="FORTALEZA", days=1, **extra):
    return {"_id": job_id, "title": "Auxiliar de Loja", "description": f"<p>{TEXT}</p>",
            "requirements": "<p>Ensino médio</p>", "city": city, "region": region, "country": "BR",
            "workplace_type": "on-site", "created_at": (NOW - timedelta(days=days)).isoformat(),
            "career_url": f"https://jobs.quickin.io/gamestation/jobs/{job_id}", **extra}


def test_quickin_keeps_the_northeast_and_remote_jobs(monkeypatch):
    pages = {
        1: [quickin_job("a", company_id={"name": "20004 INT"}, contract_id={"name": "CLT"}),
            quickin_job("b", region="São Paulo"),
            quickin_job("c", region="SP", workplace_type="remote"),
            quickin_job("d", title="BANCO DE TALENTOS: ALMOXARIFE")],
        2: [quickin_job("e", region="Pernambuco"), quickin_job("velha", days=60)],
    }
    asked = []

    def fake_get_json(url, *, params, max_retries):
        asked.append((url, params["page"]))
        return {"docs": pages[params["page"]], "pages": 9}

    monkeypatch.setattr(quickin_client, "get_json", fake_get_json)
    monkeypatch.setattr(quickin, "QUICKIN_COMPANIES", {"gamestation": ("abc", "Game Station")})
    monkeypatch.setattr(quickin_client, "QUICKIN_COMPANIES", {"gamestation": ("abc", "Game Station")})
    adapter = quickin.QuickinAdapter()

    items = adapter.discover()
    job = published(adapter, items[0])

    assert [item["_id"] for item in items] == ["a", "c", "e"]
    # Para na página em que aparecem vagas com mais de 45 dias
    assert asked == [("https://api.quickin.io/public/abc/jobs", page) for page in (1, 2)]
    assert (job.city, job.state, job.company) == ("Fortaleza", "Ceará", "Game Station")
    assert job.work_mode.value == "onsite" and job.employment_type.value == "full_time"
    assert "Requisitos" in job.description


# ---------- validação, pipeline e verificação ----------

def test_job_rejected_in_the_panel_does_not_come_back():
    job = normalize_job(himalayas.HimalayasAdapter().parse(himalayas_job("a")))

    assert validate_job(job, blocked_hashes={hash_url(str(job.source_url))}) == ["blocked_url_hash"]


def test_one_malformed_item_does_not_stop_the_source(monkeypatch, tmp_path):
    class Adapter(jobicy.JobicyAdapter):
        def discover(self):
            good = {"id": 2, "url": "https://jobicy.com/jobs/2", "jobTitle": "Backend Developer",
                    "companyName": "ACME", "jobDescription": TEXT, "pubDate": YESTERDAY.isoformat()}
            return [{**good, "id": 1, "jobTitle": ""}, good]

    result = pipeline.process_source(
        Adapter(), pipeline.UrlFilters(), NOW, raw_path=tmp_path / "raw.json"
    )

    assert [job.external_id for job in result.valid_jobs] == ["2"]


def test_jobs_that_left_the_feed_are_removed(db, monkeypatch):
    # O fixture troca a conexão em mysql_store; verify_jobs importou o nome direto
    monkeypatch.setattr(
        "scraper.verification.verify_jobs.get_db_connection", mysql_store.get_db_connection
    )

    def add(source, title, days):
        with db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO jobs (source, source_url, title, fetched_at) VALUES (%s, '', %s, %s)",
                (source, title, (NOW - timedelta(days=days)).replace(tzinfo=None)),
            )

    def titles():
        with db.cursor() as cursor:
            cursor.execute("SELECT title FROM jobs ORDER BY title")
            return [row[0] for row in cursor.fetchall()]

    assert FEED_SOURCE_MAX_STALE_DAYS["quickin"] == 3 and FEED_SOURCE_MAX_STALE_DAYS["remoteok"] == 7
    add("quickin", "1 vista hoje", 0)
    add("quickin", "2 vista anteontem", 2)
    add("quickin", "3 sumiu da listagem", 4)
    add("remoteok", "4 vista hoje", 0)
    add("remoteok", "5 ainda no prazo", 4)
    add("remoteok", "6 sumiu do feed", 8)
    add("himalayas", "7 API fora do ar há 20 dias", 20)
    add("lever", "8 outra fonte", 30)
    before = titles()

    assert verify_jobs(simulate=True) == 0
    assert titles() == before
    assert verify_jobs() == 0
    assert [title[0] for title in titles()] == ["1", "2", "4", "5", "7", "8"]


def test_one_quickin_company_failing_does_not_remove_its_jobs(db, monkeypatch):
    monkeypatch.setattr(
        "scraper.verification.verify_jobs.get_db_connection", mysql_store.get_db_connection
    )

    def add(title, company, days):
        with db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO jobs (source, source_url, title, fetched_at) "
                "VALUES ('quickin', %s, %s, %s)",
                (f"https://jobs.quickin.io/{company}/jobs/{title[0]}", title,
                 (NOW - timedelta(days=days)).replace(tzinfo=None)),
            )

    add("1 vista hoje", "gamestation", 0)
    add("2 sumiu da listagem da empresa", "gamestation", 4)
    add("3 empresa falhando há 5 dias", "infox", 5)
    add("4 já tinha sumido antes da falha", "infox", 9)
    add("5 empresa sem retorno há 11 dias", "holiste", 11)

    assert verify_jobs() == 0
    with db.cursor() as cursor:
        cursor.execute("SELECT title FROM jobs ORDER BY title")
        assert [row[0][0] for row in cursor.fetchall()] == ["1", "3"]

"""Verificação das vagas salvas, sem rede e sem banco."""
from unittest.mock import MagicMock, patch

import httpx
import pytest

from scraper.verification.verify_jobs import check_link, main, verify_jobs

MODULE = "scraper.verification.verify_jobs"
URL = "https://careers.example.com/jobs/1"


def page(status=200, body="<p>Requisitos da vaga</p>", url=URL):
    return httpx.Response(status, text=body, request=httpx.Request("GET", url))


def check(response, description=""):
    with patch(f"{MODULE}.httpx.get", return_value=response):
        return check_link(URL, description)


@pytest.mark.parametrize("status", [404, 410])
def test_removes_on_404_and_410(status):
    assert check(page(status)) == f"http_{status}"


@pytest.mark.parametrize("status", [401, 403, 429, 500, 502, 503, 999])
def test_keeps_on_block_or_server_error(status):
    assert check(page(status, "<p>Vaga encerrada</p>")) is None


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectTimeout("x"), httpx.ConnectError("x"), httpx.InvalidURL("x")],
)
def test_keeps_on_network_error(error):
    with patch(f"{MODULE}.httpx.get", side_effect=error):
        assert check_link(URL) is None


@pytest.mark.parametrize(
    "body",
    [
        "<h1>Vaga encerrada</h1>",
        "<title>Processo seletivo encerrado</title>",
        "<p>This job is no longer\n   available</p>",
        "<p>Esta vaga n&atilde;o est&aacute; mais dispon&iacute;vel</p>",
    ],
)
def test_removes_closed_job_notice(body):
    assert check(page(body=body)) == "vaga_encerrada"


@pytest.mark.parametrize(
    "body",
    [
        "",  # página vazia (SPA)
        "<p>Verify you are human</p>",  # bloqueio com status 200
        "<p>Page not found</p>",
        '<script>{"msg":"vaga encerrada"}</script><p>Requisitos</p>',
    ],
)
def test_keeps_ambiguous_pages(body):
    assert check(page(body=body)) is None


def test_keeps_when_the_phrase_belongs_to_the_job_description():
    text = "Aceitamos currículos até que this position has been filled."
    assert check(page(body=f"<p>{text}</p>"), description=text) is None


@pytest.mark.parametrize(
    "status, payload, expected",
    [
        (200, {"state": "closed"}, "vaga_encerrada"),
        (200, {"state": "open"}, None),
        (404, {}, "http_404"),
        (403, {}, None),
    ],
)
def test_github_issue(status, payload, expected):
    response = httpx.Response(status, json=payload)
    with patch(f"{MODULE}.httpx.get", return_value=response) as get:
        assert check_link("https://github.com/acme/jobs/issues/7") == expected
    assert get.call_args.args[0] == "https://api.github.com/repos/acme/jobs/issues/7"


def row(job_id, source="remotive"):
    url = f"https://careers.example.com/jobs/{job_id}"
    return (job_id, "Vaga", source, url, url, "x")


def run(total, dead, *, old_adzuna=3, **options):
    cursor = MagicMock()
    cursor.fetchall.return_value = [row(i) for i in range(total)]
    cursor.fetchone.return_value = (old_adzuna,)
    cursor.rowcount = 0
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor

    def fake_check(url, description=""):
        return "http_404" if int(url.rsplit("/", 1)[1]) < dead else None

    with (
        patch(f"{MODULE}.get_db_connection", return_value=connection),
        patch(f"{MODULE}.check_link", side_effect=fake_check) as check_url,
    ):
        code = verify_jobs(**options)
    sqls = [call.args for call in cursor.execute.call_args_list]
    return code, [args for args in sqls if args[0].startswith("DELETE")], sqls, check_url


def test_removes_up_to_the_limit():
    code, deletes, sqls, check_url = run(total=10, dead=2)

    assert code == 0
    assert deletes[0][1] == [0, 1]
    assert "source = 'adzuna'" in deletes[1][0] and deletes[1][1] == (45,)
    assert "source <> 'adzuna'" in sqls[0][0]
    assert check_url.call_count == 10  # source_url igual a apply_url: um teste só


@pytest.mark.parametrize("simulate", [False, True])
def test_brake_removes_nothing_above_twenty_percent(simulate):
    code, deletes, _, _ = run(total=10, dead=3, simulate=simulate)

    assert code == 1
    assert deletes == []


def test_simulation_removes_nothing():
    code, deletes, _, _ = run(total=10, dead=1, simulate=True)

    assert code == 0
    assert deletes == []


def test_without_testable_jobs_still_removes_adzuna_by_age():
    code, deletes, _, _ = run(total=0, dead=0)

    assert code == 0
    assert len(deletes) == 1


def test_command_line_flag():
    with patch(f"{MODULE}.verify_jobs", return_value=1) as verify:
        assert main(["--simular"]) == 1
    verify.assert_called_once_with(simulate=True)

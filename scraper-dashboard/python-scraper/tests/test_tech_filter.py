from unittest.mock import patch

import pytest

from scraper.models.job import NormalizedJob
from scraper.validation.job_validator import validate_job
from scraper.validation.tech_filter import is_tech_title


@pytest.mark.parametrize(
    "title",
    [
        "Desenvolvedor Java Junior - Salvador",
        "Desenvolvedor(a) Back End Senior",
        "Pessoa Desenvolvedora FICO",
        "Desenvolvedor III",
        "Programador Pleno",
        "[TeamGuide] Estagiário de Front-end",
        "Analista de Sistemas - BA",
        "Técnico de Suporte em Ti - João Pessoa - Pb",
        "ESTÁGIO DE MANUTENÇÃO EM IMPRESSORAS E T.I",
        "Analista de Redes - Nível 2",
        "ASSISTENTE DE DADOS - RECIFE/PE",
        "Engenheiro de Inteligência artificial (IA)",
        "Designer UX/UI Junior",
        "Estágio - Sistema de Informação",
        "Technical Project Manager - PE",
    ],
)
def test_accepts_tech_titles(title):
    assert is_tech_title(title)


@pytest.mark.parametrize(
    "title",
    [
        "Operador(a) Volante Esgoto",
        "TECNICO SEGURANÇA DO TRABALHO - (Maceió/AL)",
        "Desenvolvedor(a) de Mercado | Varejo 5G",
        "SDR - Desenvolvedor de Vendas - BA",
        "Desenvolvedor de Negócios, Analista de Marketing",
        "Programador de Produção",
        "Programador de Manutenção PCM",
        "Eletricista de Redes Ii",
        "Analista de Redes Sociais",
        "Analista Qualidade Obras",
        "Executivo(a) de Vendas de Software",
        "Promotor - Tecnologia",
        "Estágio em Marketing Digital",
        "",
        None,
    ],
)
def test_rejects_other_areas(title):
    assert not is_tech_title(title)


def make_job(source, title):
    url = {
        "adzuna": "https://www.adzuna.com.br/details/1",
        "remotive": "https://remotive.com/remote-jobs/other/1",
    }[source]
    return NormalizedJob.model_construct(
        source=source,
        source_url=url,
        apply_url=url,
        title=title,
        company="Empresa X",
        location="Brasil",
        description=(
            "Descrição longa o bastante para passar na validação de tamanho mínimo, "
            "com atividades, requisitos, benefícios e a forma de se candidatar à vaga."
        ),
        published_at=None,
        work_mode=None,
    )


@patch("scraper.validation.job_validator.check_url_alive", return_value=(True, ""))
def test_validator_rejects_non_tech_adzuna_job_before_network(check_url):
    assert validate_job(make_job("adzuna", "Operador Volante Esgoto")) == ["not_tech_job"]
    check_url.assert_not_called()


@patch("scraper.validation.job_validator.check_url_alive", return_value=(True, ""))
def test_tech_filter_applies_only_to_adzuna(check_url):
    assert "not_tech_job" not in validate_job(make_job("remotive", "Customer Success"))

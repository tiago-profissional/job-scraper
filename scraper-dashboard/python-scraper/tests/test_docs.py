"""A documentação da Fase 0 não pode se afastar do código."""
import re
from pathlib import Path

import pytest

from scraper.config import ATS_COMPANIES, QUICKIN_COMPANIES
from scraper.pipeline import ADAPTER_CLASSES
from scraper.render.policy import RENDER_DOMAINS
from scraper.sources.ats_discovery import ALLOWED_DISCOVERY_DOMAINS
from scraper.validation.job_validator import ALLOWED_DOMAINS

ROOT = Path(__file__).parents[1]
DOCS = ROOT / "docs"
STATUSES = {"Implementado", "Parcial", "Proposta"}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def allowlist_rows() -> dict[str, str]:
    rows = {}
    for line in read(DOCS / "allowlist-fontes.md").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 3 and re.fullmatch(r"[a-z_]+", cells[0]):
            rows[cells[0]] = cells[2]
    return rows


def test_every_adapter_is_in_the_allowlist_doc_and_the_validator():
    slugs = {cls.source_slug for cls in ADAPTER_CLASSES}
    assert len(slugs) == 20
    assert set(allowlist_rows()) == slugs
    assert slugs <= set(ALLOWED_DOMAINS)


def test_allowlist_doc_domains_match_the_validator():
    rows = allowlist_rows()
    for slug, domains in ALLOWED_DOMAINS.items():
        if slug not in rows:
            continue  # "github" não é uma fonte
        documented = rows[slug]
        for domain in domains:
            assert (domain in documented) or (domain == "*" and "qualquer" in documented), (slug, domain)


def test_discovery_render_and_company_lists_are_documented():
    text = read(DOCS / "allowlist-fontes.md")
    for domain in (*ALLOWED_DISCOVERY_DOMAINS, *RENDER_DOMAINS):
        assert domain in text
    for companies in ATS_COMPANIES.values():
        for company in companies:
            assert company in text
    for slug in QUICKIN_COMPANIES:
        assert slug in text


def test_migrations_seed_exactly_the_allowlisted_sources():
    sql = "".join(
        read(ROOT / "migrations" / name)
        for name in ("002_fase3_painel.sql", "005_novas_fontes.sql")
    )
    seeded = set(re.findall(r"\('([a-z_]+)',\s*'", sql))
    assert seeded == {cls.source_slug for cls in ADAPTER_CLASSES}


def test_schema_doc_lists_every_table_the_scraper_creates():
    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", read(ROOT / "scraper/storage/mysql_store.py")))
    for migration in (ROOT / "migrations").glob("*.sql"):
        created |= set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", read(migration)))
    documented = set(re.findall(r"^\| `(\w+)` \|", read(DOCS / "schema.md"), flags=re.M))
    assert created <= documented, created - documented


def adr_files():
    return sorted(p for p in (DOCS / "adr").glob("[0-9][0-9][0-9][0-9]-*.md"))


def test_adrs_have_a_valid_status_and_match_the_index():
    index = read(DOCS / "adr" / "README.md")
    files = adr_files()
    assert len(files) >= 10
    for path in files:
        status = re.search(r"^Status: (\w+)$", read(path), flags=re.M)
        assert status and status.group(1) in STATUSES, path.name
        assert path.name in index
        row = next(line for line in index.splitlines() if path.name in line)
        assert row.rstrip().endswith(f"| {status.group(1)} |"), (path.name, row)


def test_required_decisions_are_recorded():
    mysql = read(DOCS / "adr" / "0001-scraper-continua-em-mysql.md")
    assert "continua sendo o único armazenamento" in mysql
    python = read(DOCS / "adr" / "0002-arquitetura-python-mantida.md")
    assert "mantida" in python and "NestJS e Next.js não foram" in python.replace("\n", " ")


@pytest.mark.parametrize("phase", ["Fase 0", "Fase 1", "Fase 2", "Fase 3", "Fase 4", "Fase 5"])
def test_status_doc_covers_every_phase(phase):
    assert f"## {phase}" in read(DOCS / "status-fases.md")


def test_diagrams_are_mermaid():
    text = read(DOCS / "diagramas.md")
    assert text.count("```mermaid") >= 3

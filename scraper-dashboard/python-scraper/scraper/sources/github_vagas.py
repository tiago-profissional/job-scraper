"""Vagas publicadas como issues nos repositórios backend-br/vagas e frontendbr/vagas."""
import re
from datetime import date, datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from scraper.errors import describe_error, is_transient
from scraper.fetching.github_client import list_open_issues
from scraper.models.job import RawJob
from scraper.normalization.brazil_location import known_city, location_area, state_code
from scraper.normalization.job_normalizer import extract_external_apply_url
from scraper.sources.base import JobSourceAdapter

REPOSITORIES = ("backend-br/vagas", "frontendbr/vagas")

_BRACKET = re.compile(r"^\s*\[(?P<place>[^\]]*)\]\s*")
_HEADING = re.compile(r"^#{1,6}\s*(?P<name>.+?)\s*:?\s*$", re.MULTILINE)
_RULES_TITLE = re.compile(r"\b(regras|rules)\b", re.IGNORECASE)
_WORK_MODES = (
    ("hybrid", re.compile(r"h[ií]brid[oa]?|hybrid", re.IGNORECASE)),
    ("remote", re.compile(r"remot[oae]|remote|home\s*office", re.IGNORECASE)),
    ("onsite", re.compile(r"presencial|alocado|on-?site", re.IGNORECASE)),
)
_FOREIGN = re.compile(
    r"\b(m[eé]xico|portugal|argentina|chile|col[oô]mbia|uruguai|paraguai|peru|espanha|"
    r"alemanha|canad[aá]|europa|estados unidos|eua|usa)\b",
    re.IGNORECASE,
)
# O que pode vir depois do último travessão sem ser empresa
_NOT_A_COMPANY = re.compile(
    r"^(j[uú]nior|jr|pleno|pl|s[eê]nior|sr|especialista|est[aá]gio|clt|pj|remoto|remote|"
    r"h[ií]brido|presencial|home office)\b",
    re.IGNORECASE,
)
_APPLY_SECTIONS = ("como se candidatar", "how to apply")
_SKIPPED_SECTIONS = {"confirmacoes", "confirmações", "confirmations", "labels", "alocação",
                     "alocacao", "categoria", "regime", "nível", "nivel"}
_NO_RESPONSE = "_No response_"
# O JSON bruto guarda só isto: o resto da issue inclui dados do perfil de quem publicou
_KEPT_FIELDS = ("number", "title", "body", "html_url", "state", "created_at", "labels")


def _sections(body: str) -> list[tuple[str, str]]:
    """[(título, texto)]; o que vem antes do primeiro título fica com título vazio."""
    headings = list(_HEADING.finditer(body))
    result = [("", body[: headings[0].start()] if headings else body)]
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        result.append((heading["name"].strip(), body[heading.end() : end].strip()))
    return result


def _section(sections: list[tuple[str, str]], *names: str) -> str:
    for title, text in sections:
        if title.lower().startswith(names) and text != _NO_RESPONSE:
            return text
    return ""


def _clean_body(item: dict) -> str:
    body = (item.get("body") or "").replace("\r\n", "\n")
    return re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)


def _first_link(text: str) -> str | None:
    # O prefixo evita um aviso do BeautifulSoup quando a seção é só a URL
    return extract_external_apply_url("Link: " + text.replace("*", ""))


def _apply_url(sections: list[tuple[str, str]], body: str) -> str | None:
    """Link da seção "Como se candidatar"; sem essa seção, o primeiro link do texto.

    Seção sem link (só e-mail) não cai no texto todo: o link achado seria o site
    da empresa, não o da candidatura.
    """
    for title, text in sections:
        if title.lower().startswith(_APPLY_SECTIONS):
            return _first_link(text)
    return _first_link(body)


def _work_mode(*texts: str) -> str | None:
    for text in texts:
        for mode, pattern in _WORK_MODES:
            if pattern.search(text or ""):
                return mode
    return None


def _area(*places: str) -> list[str]:
    """Estado e cidade de "Valinhos/SP", "Recife - Híbrido" ou "São Paulo - SP"."""
    for place in places:
        for _, pattern in _WORK_MODES:
            place = pattern.sub(" ", place or "")
        parts = [
            re.sub(r"^\s*em\s+", "", part).strip()
            for part in re.split(r"\s+-\s+|[/,|()\n]", place)
        ]
        parts = [part for part in parts if part and part.lower() not in ("brasil", "brazil")]
        if not parts:
            continue
        city = known_city(parts[0])
        if len(parts) >= 2 and state_code(parts[1]):
            return location_area(state_code(parts[1]), parts[0])
        if city:
            return location_area(city[1], city[0])
        if state_code(parts[0]):
            return location_area(state_code(parts[0]))
    return []


def _split_title(title: str, body: str) -> tuple[str, str, str]:
    """"[Remoto] Dev Java na ACME" -> ("Remoto", "Dev Java", "ACME")."""
    match = _BRACKET.match(title)
    place = match["place"].strip() if match else ""
    text = title[match.end() :] if match else title
    # Emojis no fim do título não fazem parte do nome da empresa
    text = re.sub(r"[^\w)\].!+#]+$", "", text.strip())

    for pattern in (
        r"^(?P<title>.+)\s(?:na|no|at|@)\s+(?P<company>[^()]{2,60})$",
        r"^(?P<title>.+?)\s*\(\s*(?P<company>[^()]{2,40})\s*\)+$",
        r"^(?P<title>.+)\s[-–—|]\s*(?P<company>[^()–—|]{2,60})$",
    ):
        found = re.match(pattern, text)
        if not found:
            continue
        company = found["company"].strip()
        if _NOT_A_COMPANY.match(company):
            continue
        # "(Strider)" é empresa, "(USD)" e "(Net+React)" não: a empresa aparece num link
        if pattern.endswith(r"\)+$") and not re.search(
            rf"https?://[^\s/]*{re.escape(company.lower())}", body.lower()
        ):
            continue
        return place, found["title"].rstrip(" -–—"), company
    return place, text, ""


class GithubVagasAdapter(JobSourceAdapter):
    source_slug = "github_vagas"

    def discover(self) -> list[dict]:
        items: list[dict] = []
        without_link = 0
        for repo in REPOSITORIES:
            try:
                issues = list_open_issues(repo)
            except Exception as err:
                print(f"Error fetching GitHub issues of {repo}: {describe_error(err)}")
                if is_transient(err):
                    self.record_transient_error(f"github_vagas {repo}: {describe_error(err)}")
                continue
            for issue in issues:
                if not self._is_job(issue):
                    continue
                body = _clean_body(issue)
                if not _apply_url(_sections(body), body):
                    without_link += 1
                    continue
                items.append({**{key: issue.get(key) for key in _KEPT_FIELDS}, "_repo": repo})
        if without_link:
            print(f"github_vagas: {without_link} issue(s) sem link de candidatura (só e-mail).")
        return items

    @staticmethod
    def _is_job(issue: dict) -> bool:
        title = issue.get("title") or ""
        if issue.get("state") != "open" or _RULES_TITLE.search(title):
            return False
        bracket = _BRACKET.match(title)
        if bracket and _FOREIGN.search(bracket["place"]):
            return False
        valid_until = _section(_sections(_clean_body(issue)), "válida até", "valid until")
        try:
            return date.fromisoformat(valid_until) >= datetime.now(timezone.utc).date()
        except ValueError:  # campo ausente ou em outro formato
            return True

    def fetch(self, item: dict) -> dict:
        return item

    def parse(self, item: dict) -> RawJob:
        body = _clean_body(item)
        sections = _sections(body)
        place, title, company = _split_title(item.get("title") or "", body)
        labels = " ".join(
            label.get("name", "") for label in item.get("labels") or [] if isinstance(label, dict)
        )
        stated_place = _section(sections, "localização", "location", "local")
        stated_mode = _section(sections, "modelo de trabalho", "work model")
        description = "\n\n".join(
            "\n".join(part for part in (name, text) if part)
            for name, text in sections
            if name.lower() not in _SKIPPED_SECTIONS and text and text != _NO_RESPONSE
        )

        return RawJob(
            source=self.source_slug,
            source_url=item.get("html_url", ""),
            apply_url=_apply_url(sections, body),
            external_id=self.source_external_id(item),
            title=title,
            company=company,
            # Escapa "<" para o normalizador não tratar o markdown como HTML
            description=description.replace("**", "").replace("<", "&lt;"),
            location=place or stated_place.split("\n")[0],
            location_area=_area(place, stated_place),
            work_mode=_work_mode(place, stated_mode, labels),
            category="Tecnologia",
            published_at=item.get("created_at"),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def canonicalize_url(self, url: str) -> str:
        parts = urlsplit(str(url))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def source_external_id(self, raw_job: dict) -> str | None:
        number = raw_job.get("number")
        return f"{raw_job.get('_repo', '')}#{number}" if number is not None else None

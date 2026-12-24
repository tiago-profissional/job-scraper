import html
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from scraper.config import NORTHEAST_ONLY_BOARDS
from scraper.fetching.http_client import (
    check_url_alive,
    hash_url,
    is_github_issue_job_posting,
)
from scraper.fetching.job_scope import (
    FEED_SOURCE_MAX_STALE_DAYS,
    MAX_JOB_AGE_DAYS,
    NORTHEAST_STATES,
    matches_target_scope,
)
from scraper.models.job import NormalizedJob, WorkMode
from scraper.normalization.job_normalizer import (
    extract_external_apply_url,
    is_github_url,
)
from scraper.storage.mysql_store import enqueue_quarantine, upsert_url_status

ALLOWED_DOMAINS = {
    "adzuna": ("adzuna.com.br",),
    "remotive": ("remotive.com",),
    "arbeitnow": ("arbeitnow.com", "github.com"),
    "greenhouse": ("greenhouse.io",),
    "ashby": ("ashbyhq.com",),
    "lever": ("lever.co",),
    "smartrecruiters": ("smartrecruiters.com",),
    "workable": ("workable.com",),
    "breezy": ("breezy.hr",),
    "ats_discovery": (
        "inhire.app",
        "solides.jobs",
        "lever.co",
        "ashbyhq.com",
        "greenhouse.io",
    ),
    "jooble": ("*",),
    "serpapi": ("*",),
    "loopcv": ("*",),
    "theirstack": ("*",),
    "github_vagas": ("github.com",),
    "jobicy": ("jobicy.com",),
    "remoteok": ("remoteok.com",),
    "himalayas": ("himalayas.app",),
    "weworkremotely": ("weworkremotely.com",),
    "quickin": ("quickin.io",),
    "github": ("github.com",),
}

JOB_PATH_PATTERNS = {
    "adzuna": re.compile(r"^/details/\d+/?$"),
}

MIN_DESCRIPTION_LENGTH = 80

BLOCKED_PATH_SEGMENTS = {
    "login_page": {"login", "signin", "entrar"},
    "search_page": {"search", "busca"},
}

GENERIC_TITLES = {"vagas", "jobs", "resultados", "search results"}

# Padrões para barrar vagas em alemão / outros idiomas fora do escopo PT/EN
GERMAN_GENDER_TAG = re.compile(r"\([mwfd]/[mwfd]/[mwfd]\)", re.IGNORECASE)
GERMAN_RECRUITMENT_WORDS = (
    "wir suchen",
    "deine aufgaben",
    "dein profil",
    "kenntnisse",
    "erfahrung",
    "vollzeit",
    "teilzeit",
    "gehalt",
    "bewerbung",
    "unbefristet",
    "standort",
)

FOREIGN_ONLY_RESTRICTIONS = (
    "us only",
    "usa only",
    "uk only",
    "germany only",
    "nur in deutschland",
    "eu only",
    "europe only",
    "canada only",
)

AMBIGUOUS_SOFT_404_REASONS = {
    "soft_404_no_job_signals",
    "soft_404_thin_or_empty_page",
}


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _clean_quarantine_text(text: str) -> str:
    without_scripts = re.sub(
        r"<(script|style)\b[^>]*>.*?</\1>",
        " ",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    without_tags = re.sub(r"<[^>]+>", " ", without_scripts)
    return re.sub(r"\s+", " ", html.unescape(without_tags)).strip()[:3000]


def _cache_validation_failure(
    source: str,
    url: str,
    reason: str,
    clean_text: str,
) -> None:
    if reason in {"blocked_url_hash", "domain_failure_limit"}:
        return

    http_code = None
    match = re.match(r"dead_link_(\d+)$", reason)
    if match:
        http_code = int(match.group(1))

    if reason in AMBIGUOUS_SOFT_404_REASONS:
        upsert_url_status(url, "quarantine", http_code)
        enqueue_quarantine(source, url, reason, _clean_quarantine_text(clean_text))
    elif http_code in {404, 410} or reason.startswith("soft_404_"):
        upsert_url_status(url, "dead", http_code)
    else:
        upsert_url_status(url, "quarantine", http_code)


def _domain_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    if "*" in allowed:
        return True
    return any(host == d or host.endswith("." + d) for d in allowed)


def _check_page_type(source: str, path: str) -> list[str]:
    """Rejects login pages, search pages, and others that do not represent a single job."""
    segments = set(path.lower().strip("/").split("/")) if path else set()

    blocked = [
        reason
        for reason, words in BLOCKED_PATH_SEGMENTS.items()
        if segments & words
    ]
    if blocked:
        return blocked

    pattern = JOB_PATH_PATTERNS.get(source)
    if pattern and not pattern.match(path):
        return ["not_a_job_page"]
    return []


def _is_unsupported_language(job: NormalizedJob) -> bool:
    """Detecta vagas em alemão (muito comuns no Arbeitnow) ou fora de PT/EN."""
    sample = f"{job.title} {job.description[:1500]}".lower()
    if GERMAN_GENDER_TAG.search(sample):
        return True
    german_hits = sum(1 for word in GERMAN_RECRUITMENT_WORDS if word in sample)
    return german_hits >= 2


def _is_outside_target_scope(job: NormalizedJob) -> bool:
    """Garante que vagas de fontes globais sejam remotas aceitando BR ou dentro do Brasil."""
    if job.source == "adzuna":
        return False

    location_text = f"{job.location or ''} {job.title}".lower()

    if any(restriction in location_text for restriction in FOREIGN_ONLY_RESTRICTIONS):
        return True

    target_text = f"{location_text} {job.description}"
    is_remote = job.work_mode == WorkMode.REMOTE or matches_target_scope(target_text)
    return not is_remote


def validate_job(
    job: NormalizedJob,
    *,
    blocked_hashes: set[str] | None = None,
    approved_signatures: list[dict[str, object]] | None = None,
    domain_failures: dict[str, int] | None = None,
    quarantine_text: str | None = None,
    skip_link_check: bool = False,
) -> list[str]:
    """Returns rejection reasons for a job. An empty list indicates a valid job.

    skip_link_check é da aprovação manual: a página já foi baixada pelo worker e
    a checagem de "sem sinais de vaga" é justamente o que mandou o item à quarentena.
    """
    reasons = []

    if not job.title:
        reasons.append("missing_title")
    elif job.title.strip().lower() in GENERIC_TITLES:
        reasons.append("generic_title")

    if not job.company:
        reasons.append("missing_company")

    if not job.description:
        reasons.append("missing_description")
    elif len(job.description.strip()) < MIN_DESCRIPTION_LENGTH:
        reasons.append("description_too_short")

    # Filtro de idioma e escopo antes de gastar requisição HTTP
    if not reasons:
        if _is_unsupported_language(job):
            reasons.append("unsupported_language")
        elif _is_outside_target_scope(job):
            reasons.append("outside_target_scope")
        elif job.source == "adzuna" and job.state not in NORTHEAST_STATES:
            reasons.append("outside_northeast")

    # Filtro de validade por data de publicação
    if job.published_at:
        now_utc = datetime.now(timezone.utc)
        pub_utc = _to_utc(job.published_at)
        if pub_utc > now_utc + timedelta(days=1):
            reasons.append("published_in_future")
        elif pub_utc < now_utc - timedelta(days=MAX_JOB_AGE_DAYS):
            reasons.append("job_expired_by_date")

    url = str(job.source_url) if job.source_url else ""
    parts = urlsplit(url)
    allowed = ALLOWED_DOMAINS.get(job.source)

    if not url:
        reasons.append("missing_url")
    elif parts.scheme not in ("http", "https") or not parts.hostname:
        reasons.append("invalid_url")
    elif allowed is None:
        reasons.append("source_not_allowed")
    elif not _domain_allowed(parts.hostname, allowed):
        reasons.append("domain_not_allowed")
    else:
        reasons.extend(_check_page_type(job.source, parts.path))

    # Validação de rede (source_url + apply_url)
    # Adzuna fica de fora: são milhares de links e poucas falhas bloqueiam o domínio.
    # Fontes de API/RSS também: a presença na listagem já diz que a vaga está aberta.
    # E os quadros de NORTHEAST_ONLY_BOARDS: a vaga acabou de vir da API da empresa.
    board = (job.external_id or "").split(":")[0]
    is_feed = (
        job.source in FEED_SOURCE_MAX_STALE_DAYS
        or board in NORTHEAST_ONLY_BOARDS.get(job.source, {})
    )
    check_links = job.source != "adzuna" and not is_feed and not skip_link_check
    # Sem a checagem do link, uma vaga rejeitada no painel voltaria na coleta seguinte
    if not reasons and (is_feed or job.source == "github_vagas"):
        if hash_url(url) in (blocked_hashes or ()):
            reasons.append("blocked_url_hash")
    if not reasons and url:
        is_github_issue = parts.hostname == "github.com" and "/issues/" in parts.path
        if is_github_issue:
            # github_vagas: a issue acabou de vir aberta da própria API do GitHub
            if job.source != "github_vagas" and not is_github_issue_job_posting(url):
                reasons.append("github_issue_not_valid_job")
        elif check_links:
            check_options = {}
            if blocked_hashes is not None:
                check_options["blocked_hashes"] = blocked_hashes
            if approved_signatures is not None:
                check_options["approved_signatures"] = approved_signatures
            if domain_failures is not None:
                check_options["domain_failures"] = domain_failures
            is_alive, error_reason = check_url_alive(
                url,
                source=job.source,
                **check_options,
            )
            if not is_alive:
                reasons.append(error_reason)
                _cache_validation_failure(
                    job.source,
                    url,
                    error_reason,
                    quarantine_text or job.description or "",
                )

        target_apply_url = str(job.apply_url) if job.apply_url else None
        if (
            is_github_issue
            and job.description
            and (not target_apply_url or is_github_url(target_apply_url))
        ):
            extracted_url = extract_external_apply_url(job.description)
            if extracted_url:
                target_apply_url = extracted_url
                job.apply_url = extracted_url
        elif (
            not target_apply_url
            and job.source in {
                "adzuna",
                "remotive",
                "arbeitnow",
                "greenhouse",
                "ashby",
                "lever",
                "smartrecruiters",
                "workable",
                "breezy",
                "ats_discovery",
                "jooble",
                "serpapi",
                "loopcv",
                "theirstack",
                "github_vagas",
                "jobicy",
                "remoteok",
                "himalayas",
                "weworkremotely",
                "quickin",
            }
            and not is_github_url(url)
        ):
            target_apply_url = url
            job.apply_url = url

        if not target_apply_url:
            reasons.append("missing_apply_url")
        else:
            try:
                apply_parts = urlsplit(target_apply_url)
            except ValueError:
                reasons.append("invalid_apply_url")
                return reasons
            if apply_parts.scheme not in ("http", "https") or not apply_parts.hostname:
                reasons.append("invalid_apply_url")
            elif is_github_url(target_apply_url):
                reasons.append("apply_url_points_to_github")
            elif check_links and not reasons and target_apply_url != url:
                apply_alive, apply_error = check_url_alive(
                    target_apply_url,
                    require_job_posting=False,
                )
                if not apply_alive:
                    reasons.append(f"apply_{apply_error}")
                    _cache_validation_failure(
                        job.source,
                        target_apply_url,
                        apply_error,
                        job.description or "",
                    )

    return reasons


def split_valid_invalid(
    jobs: list[NormalizedJob],
    *,
    blocked_hashes: set[str] | None = None,
    approved_signatures: list[dict[str, object]] | None = None,
) -> tuple[list[NormalizedJob], list[tuple[NormalizedJob, list[str]]]]:
    """Separates valid from invalid jobs, preserving the specific rejection reasons."""
    valid, invalid = [], []
    domain_failures: dict[str, int] = {}
    for job in jobs:
        reasons = validate_job(
            job,
            blocked_hashes=blocked_hashes,
            approved_signatures=approved_signatures,
            domain_failures=domain_failures,
        )
        if reasons:
            invalid.append((job, reasons))
        else:
            valid.append(job)
    return valid, invalid
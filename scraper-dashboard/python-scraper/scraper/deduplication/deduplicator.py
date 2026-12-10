import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def normalize_key_part(text: str | None) -> str:
    """Clean text for comparison only (never shown to users)."""
    if not text:
        return ""

    decomposed = unicodedata.normalize("NFKD", text.lower())

    without_accents = "".join(
        c for c in decomposed if not unicodedata.combining(c)
    )

    return " ".join(without_accents.split())


TRACKING_PARAMS = {"gclid", "fbclid", "msclkid"}


def _is_tracking(name: str) -> bool:
    name = name.lower()
    return name.startswith("utm_") or name in TRACKING_PARAMS


def strip_tracking_params(url: str) -> str:
    """Remove tracking params (utm_*, gclid...) and keep the meaningful ones."""
    parts = urlsplit(url)
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not _is_tracking(k)
    ]
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment)
    )


def canonical_url(url: str | None) -> str:
    """One standard form per job URL, used only for comparison."""
    if url is None:
        return ""
    url = str(url).strip()
    if not url:
        return ""

    parts = urlsplit(strip_tracking_params(url.strip()))
    path = parts.path.rstrip("/") or "/"
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, query, "")
    )


def source_id_key(job) -> tuple[str, str] | None:
    source = (job.source or "").strip().lower()
    external_id = "" if job.external_id is None else str(job.external_id).strip()
    if not source or not external_id:
        return None
    return (source, external_id)


def canonical_url_key(job) -> str | None:
    return canonical_url(job.source_url) or None


def content_key(job) -> tuple[str, str, str, str] | None:
    company = normalize_key_part(job.company)
    title = normalize_key_part(job.title)
    if not company or not title:
        return None
    return (
        company,
        title,
        normalize_key_part(job.city),
        normalize_key_part(job.state),
    )


def content_hash(job) -> str:
    parts = [
        normalize_key_part(job.title),
        normalize_key_part(job.company),
        normalize_key_part(job.description),
        normalize_key_part(job.city),
        normalize_key_part(job.state),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def find_duplicate(job, existing_jobs):
    job_src_id = source_id_key(job)
    job_url_key = canonical_url_key(job)
    job_content = content_key(job)

    if job_src_id is not None:
        for existing in existing_jobs:
            if source_id_key(existing) == job_src_id:
                return existing

    if job_url_key is not None:
        for existing in existing_jobs:
            if canonical_url_key(existing) == job_url_key:
                return existing

    if job_content is not None:
        for existing in existing_jobs:
            if content_key(existing) == job_content:
                return existing

    return None


UPDATABLE_FIELDS = ("title", "company", "description", "city", "state", "fetched_at")


def merge_jobs(
    existing_jobs: list,
    new_jobs: list,
    seen_at: datetime | str | None = None,
) -> dict[str, int]:
    counts = {"added": 0, "updated": 0, "unchanged": 0}

    for new_job in new_jobs:
        dup = find_duplicate(new_job, existing_jobs)
        if dup is None:
            if seen_at is not None:
                new_job.first_seen_at = seen_at
                new_job.last_seen_at = seen_at
            existing_jobs.append(new_job)
            counts["added"] += 1
        else:
            if seen_at is not None:
                dup.last_seen_at = seen_at
            # A área não entra no content_hash, então é preenchida à parte
            if getattr(new_job, "category", None):
                dup.category = new_job.category

            new_h = getattr(new_job, "content_hash", None) or content_hash(new_job)
            old_h = getattr(dup, "content_hash", None) or content_hash(dup)

            if new_h == old_h:
                counts["unchanged"] += 1
            else:
                for field in UPDATABLE_FIELDS:
                    setattr(dup, field, getattr(new_job, field))
                counts["updated"] += 1

    return counts

# ---------- Índice de duplicidade em 4 níveis (usado na gravação no MySQL) ----------

LEVEL_EXTERNAL_ID = "external_id"
LEVEL_CANONICAL_URL = "canonical_url"
LEVEL_CONTENT_HASH = "content_hash"
LEVEL_SIMILARITY = "similarity"

SIMILARITY_THRESHOLD = 0.92
# Palavras que mudam a vaga: "Analista I" e "Analista II" não são a mesma vaga
_DISTINCTIVE_WORDS = {
    "jr", "junior", "pl", "pleno", "sr", "senior", "estagio", "estagiario", "trainee",
    "aprendiz", "i", "ii", "iii", "iv", "v", "lead", "especialista", "coordenador",
    "gerente", "diretor", "assistente", "auxiliar", "analista",
}


def _distinctive_marks(title_norm: str) -> frozenset[str]:
    return frozenset(
        token for token in title_norm.split() if token in _DISTINCTIVE_WORDS or token.isdigit()
    )


@dataclass
class JobEntry:
    """Uma vaga conhecida: do banco (`ref` = id) ou do lote que está sendo gravado."""

    source: str
    external_id: str | None
    url_key: str | None
    content_hash: str
    title_norm: str
    key: tuple | None
    ref: object = None


def entry_for(job, *, ref=None) -> JobEntry:
    source_id = source_id_key(job)
    return JobEntry(
        source=(job.source or "").strip().lower(),
        external_id=source_id[1] if source_id else None,
        url_key=canonical_url_key(job),
        content_hash=getattr(job, "content_hash", None) or content_hash(job),
        title_norm=normalize_key_part(job.title),
        key=content_key(job),
        ref=ref,
    )


class JobIndex:
    """Acha a vaga já conhecida que corresponde a uma nova, do nível mais forte ao mais fraco.

    1. ID externo da fonte  2. URL canônica  3. content_hash  4. similaridade
    (mesma empresa e local, título igual ou quase igual sem diferença de nível/senioridade).
    """

    def __init__(self):
        self._by_id: dict[tuple[str, str], JobEntry] = {}
        self._by_url: dict[str, JobEntry] = {}
        self._by_hash: dict[str, JobEntry] = {}
        self._by_place: dict[tuple, list[JobEntry]] = {}

    @staticmethod
    def _place(key: tuple) -> tuple:
        return (key[0], key[2], key[3])  # empresa, cidade, estado

    def add(self, entry: JobEntry) -> JobEntry:
        if entry.external_id:
            self._by_id.setdefault((entry.source, entry.external_id), entry)
        if entry.url_key:
            self._by_url.setdefault(entry.url_key, entry)
        self._by_hash.setdefault(entry.content_hash, entry)
        if entry.key:
            self._by_place.setdefault(self._place(entry.key), []).append(entry)
        return entry

    def rehash(self, entry: JobEntry, new_hash: str) -> None:
        if self._by_hash.get(entry.content_hash) is entry:
            del self._by_hash[entry.content_hash]
        entry.content_hash = new_hash
        self._by_hash.setdefault(new_hash, entry)

    def has_hash(self, value: str) -> bool:
        return value in self._by_hash

    def find(self, job) -> tuple[str, JobEntry] | None:
        probe = entry_for(job)
        if probe.external_id:
            found = self._by_id.get((probe.source, probe.external_id))
            if found:
                return LEVEL_EXTERNAL_ID, found
        if probe.url_key:
            found = self._by_url.get(probe.url_key)
            if found:
                return LEVEL_CANONICAL_URL, found
        found = self._by_hash.get(probe.content_hash)
        if found:
            return LEVEL_CONTENT_HASH, found
        if probe.key:
            marks = _distinctive_marks(probe.title_norm)
            for candidate in self._by_place.get(self._place(probe.key), ()):
                if candidate.key == probe.key:
                    return LEVEL_SIMILARITY, candidate
                if candidate.source == probe.source:
                    continue  # na mesma fonte, só título idêntico conta (IDs diferentes = vagas diferentes)
                if _distinctive_marks(candidate.title_norm) != marks:
                    continue
                ratio = SequenceMatcher(None, candidate.title_norm, probe.title_norm).ratio()
                if ratio >= SIMILARITY_THRESHOLD:
                    return LEVEL_SIMILARITY, candidate
        return None

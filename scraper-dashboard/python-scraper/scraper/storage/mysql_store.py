import os
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from urllib.parse import urlsplit

import pymysql

try:
    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv())
    if not os.getenv("DB_HOST"):
        load_dotenv(find_dotenv(".env.local"))
except ImportError:
    pass

from scraper.fetching.http_client import hash_url
from scraper.deduplication.deduplicator import (
    LEVEL_CONTENT_HASH,
    LEVEL_SIMILARITY,
    JobIndex,
    content_hash,
    entry_for,
)
from scraper.models.job import NormalizedJob

REQUIRED_COLUMNS: dict[str, str] = {
    "source": "VARCHAR(50) NOT NULL DEFAULT 'unknown'",
    "source_url": "TEXT NULL",
    "apply_url": "TEXT NULL",
    "external_id": "VARCHAR(255) NULL",
    "title": "VARCHAR(255) NOT NULL DEFAULT ''",
    "company": "VARCHAR(255) NULL",
    "description": "LONGTEXT NULL",
    "work_mode": "VARCHAR(50) NULL",
    "seniority": "VARCHAR(50) NULL",
    "employment_type": "VARCHAR(50) NULL",
    "city": "VARCHAR(100) NULL",
    "state": "VARCHAR(100) NULL",
    "published_at": "DATETIME NULL",
    "fetched_at": "DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP",
    "content_hash": "VARCHAR(64) NULL",
}


def database_target() -> tuple[str, int, str]:
    """Host, porta e nome do banco (nunca a senha), como o scraper vai conectar."""
    host = os.getenv("DB_HOST", "127.0.0.1")
    if host.lower() == "localhost":
        host = "127.0.0.1"
    return host, int(os.getenv("DB_PORT", 3306)), os.getenv("DB_NAME", "vagas_nordestinas")


def get_db_connection():
    host, port, database = database_target()
    user = os.getenv("DB_USER", "root")
    password = os.getenv("DB_PASSWORD", "")

    ssl_config = None
    if "aivencloud.com" in host or os.getenv("DB_USE_SSL", "").lower() == "true":
        ssl_config = {"ssl": True}

    return pymysql.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        ssl=ssl_config,
        autocommit=True,
        connect_timeout=10,
    )


_COLUMN_FLAGS: dict[tuple[str, str, str], tuple[bool, float]] = {}
_MISSING_RECHECK_SECONDS = 60.0


def has_column(table: str, column: str) -> bool:
    """A coluna existe no banco atual? (migrations manuais são opcionais)

    Presença fica em cache; ausência é conferida de novo a cada minuto, para um
    worker já rodando perceber uma migration aplicada depois.
    """
    key = (database_target()[2], table, column)
    cached = _COLUMN_FLAGS.get(key)
    if cached and (cached[0] or time.monotonic() - cached[1] < _MISSING_RECHECK_SECONDS):
        return cached[0]
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s",
                (table, column),
            )
            present = cursor.fetchone()[0] > 0
    finally:
        connection.close()
    _COLUMN_FLAGS[key] = (present, time.monotonic())
    return present


def clear_schema_cache() -> None:
    _COLUMN_FLAGS.clear()


def _normalize_external_id(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def _ensure_schema(cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INT AUTO_INCREMENT PRIMARY KEY,
            source VARCHAR(50) NOT NULL,
            source_url TEXT NOT NULL,
            apply_url TEXT NULL,
            external_id VARCHAR(255) NULL,
            title VARCHAR(255) NOT NULL,
            company VARCHAR(255) NULL,
            description LONGTEXT NULL,
            work_mode VARCHAR(50) NULL,
            seniority VARCHAR(50) NULL,
            employment_type VARCHAR(50) NULL,
            city VARCHAR(100) NULL,
            state VARCHAR(100) NULL,
            published_at DATETIME NULL,
            fetched_at DATETIME NOT NULL,
            content_hash VARCHAR(64) UNIQUE NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
    """)

    cursor.execute("SHOW COLUMNS FROM jobs")
    column_rows = cursor.fetchall()
    existing_columns = {row[0] for row in column_rows}
    column_types = {row[0]: str(row[1]).lower() for row in column_rows}

    for col_name, col_definition in REQUIRED_COLUMNS.items():
        if col_name not in existing_columns:
            cursor.execute(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_definition}")

    if "external_id" in existing_columns:
        external_id_type = column_types["external_id"]
        if external_id_type.startswith("varchar("):
            try:
                external_id_length = int(external_id_type[8:-1])
            except ValueError:
                external_id_length = 0
            if external_id_length < 255:
                cursor.execute(
                    "ALTER TABLE jobs MODIFY COLUMN external_id VARCHAR(255) NULL"
                )
        elif external_id_type not in {"text", "mediumtext", "longtext"}:
            cursor.execute(
                "ALTER TABLE jobs MODIFY COLUMN external_id VARCHAR(255) NULL"
            )

    cursor.execute("SHOW INDEX FROM jobs WHERE Column_name = 'content_hash' AND Non_unique = 0")
    if not cursor.fetchone():
        cursor.execute("ALTER TABLE jobs ADD UNIQUE INDEX idx_jobs_content_hash (content_hash)")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS scraper_url_cache (
            url_hash CHAR(64) PRIMARY KEY,
            url TEXT NOT NULL,
            domain VARCHAR(255) NULL,
            status VARCHAR(32) NOT NULL,
            http_code SMALLINT NULL,
            fail_count INT NOT NULL DEFAULT 0,
            retry_after DATETIME NULL,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS quarantine_jobs (
            id BIGINT AUTO_INCREMENT PRIMARY KEY,
            source VARCHAR(50) NOT NULL,
            url TEXT NOT NULL,
            domain VARCHAR(255) NULL,
            quarantine_reason VARCHAR(100) NOT NULL,
            clean_text TEXT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_quarantine_url_status (url(255), status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS blocked_signatures (
            id BIGINT AUTO_INCREMENT PRIMARY KEY,
            domain VARCHAR(255) NULL,
            pattern_type VARCHAR(32) NOT NULL,
            pattern_value TEXT NOT NULL,
            confidence DECIMAL(5, 4) NULL,
            approved BOOLEAN NOT NULL DEFAULT FALSE,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_blocked_signatures_approved (approved)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)


def get_blocked_url_hashes(*, include_processed: bool = True) -> set[str]:
    """Hashes de URLs a pular. `include_processed=False` deixa de fora as já publicadas.

    A coleta usa False: uma vaga publicada precisa voltar ao pipeline para ser
    atualizada ou ter o fetched_at renovado; só a checagem de link é poupada
    (ver get_recently_verified_url_hashes).
    """
    statuses = "'processed', 'dead'" if include_processed else "'dead'"
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(f"""
                SELECT url_hash
                FROM scraper_url_cache
                WHERE status IN ({statuses})
                   OR (status = 'quarantine' AND retry_after > UTC_TIMESTAMP())
            """)
            return {row[0] for row in cursor.fetchall()}
    finally:
        connection.close()


def get_recently_verified_url_hashes(max_age_hours: int = 72) -> set[str]:
    """URLs de vagas publicadas cujo link foi checado há pouco (não precisa checar de novo)."""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                "SELECT url_hash FROM scraper_url_cache WHERE status = 'processed' "
                "AND updated_at >= DATE_SUB(UTC_TIMESTAMP(), INTERVAL %s HOUR)",
                (max_age_hours,),
            )
            return {row[0] for row in cursor.fetchall()}
    finally:
        connection.close()


def get_existing_job_url_hashes() -> set[str]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                "SELECT source_url FROM jobs WHERE source_url IS NOT NULL AND source_url != ''"
            )
            return {hash_url(str(row[0])) for row in cursor.fetchall()}
    finally:
        connection.close()


def upsert_url_status(url: str, status: str, http_code: int | None) -> None:
    parts = urlsplit(url)
    if http_code in {404, 410}:
        status = "dead"

    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                """
                INSERT INTO scraper_url_cache (
                    url_hash, url, domain, status, http_code, fail_count,
                    retry_after, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    IF(%s = 'processed', 0, 1),
                    CASE
                        WHEN %s IN ('processed', 'dead') THEN NULL
                        ELSE DATE_ADD(UTC_TIMESTAMP(), INTERVAL 24 HOUR)
                    END,
                    UTC_TIMESTAMP()
                )
                ON DUPLICATE KEY UPDATE
                    retry_after = CASE
                        WHEN VALUES(status) IN ('processed', 'dead') THEN NULL
                        WHEN fail_count = 0 THEN DATE_ADD(UTC_TIMESTAMP(), INTERVAL 24 HOUR)
                        WHEN fail_count = 1 THEN DATE_ADD(UTC_TIMESTAMP(), INTERVAL 7 DAY)
                        ELSE DATE_ADD(UTC_TIMESTAMP(), INTERVAL 30 DAY)
                    END,
                    status = VALUES(status),
                    http_code = VALUES(http_code),
                    fail_count = CASE
                        WHEN VALUES(status) = 'processed' THEN 0
                        ELSE fail_count + 1
                    END,
                    updated_at = UTC_TIMESTAMP()
                """,
                (
                    hash_url(url),
                    url,
                    parts.hostname,
                    status,
                    http_code,
                    status,
                    status,
                ),
            )
    finally:
        connection.close()


def get_approved_signatures() -> list[dict[str, object]]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute("""
                SELECT domain, pattern_type, pattern_value, confidence
                FROM blocked_signatures
                WHERE approved = 1
            """)
            return [
                {
                    "domain": row[0],
                    "pattern_type": row[1],
                    "pattern_value": row[2],
                    "confidence": row[3],
                }
                for row in cursor.fetchall()
            ]
    finally:
        connection.close()


def enqueue_quarantine(
    source: str,
    url: str,
    reason: str,
    clean_text: str,
) -> None:
    parts = urlsplit(url)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                """
                INSERT INTO quarantine_jobs (
                    source, url, domain, quarantine_reason, clean_text, status
                )
                SELECT %s, %s, %s, %s, %s, 'pending'
                FROM DUAL
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM quarantine_jobs
                    WHERE url = %s AND status = 'pending'
                )
                """,
                (source, url, parts.hostname, reason, clean_text, url),
            )
    finally:
        connection.close()


QUALITY_REVIEW_REASON = "quality_review"


def enqueue_quality_review(job: NormalizedJob, score: int, summary: str = "") -> bool:
    """Guarda a vaga (score de 50 a 74) para revisão. False se a migration 004 faltar."""
    if not (has_column("quarantine_jobs", "job_json") and has_column("quarantine_jobs", "quality_score")):
        return False
    url = str(job.source_url)
    preview = f"{summary}\n\n{job.title} - {job.company or ''}\n{job.description or ''}"[:3000]
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                """
                INSERT INTO quarantine_jobs (
                    source, url, domain, quarantine_reason, clean_text, status,
                    quality_score, job_json
                )
                SELECT %s, %s, %s, %s, %s, 'pending', %s, %s
                FROM DUAL
                WHERE NOT EXISTS (
                    SELECT 1 FROM quarantine_jobs WHERE url = %s AND status = 'pending'
                )
                """,
                (job.source, url, urlsplit(url).hostname, QUALITY_REVIEW_REASON, preview,
                 score, job.model_dump_json(), url),
            )
    finally:
        connection.close()
    return True


def get_pending_quarantine_jobs(limit: int = 20) -> list[dict[str, object]]:
    if limit < 1:
        raise ValueError("limit must be at least 1.")

    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                """
                SELECT id, source, url, domain, quarantine_reason, clean_text
                FROM quarantine_jobs
                WHERE status = 'pending' AND quarantine_reason <> 'quality_review'
                ORDER BY created_at, id
                LIMIT %s
                """,
                (limit,),
            )
            return [
                {
                    "id": row[0],
                    "source": row[1],
                    "url": row[2],
                    "domain": row[3],
                    "quarantine_reason": row[4],
                    "clean_text": row[5] or "",
                }
                for row in cursor.fetchall()
            ]
    finally:
        connection.close()


def save_learned_signature(
    domain: str,
    pattern_type: str,
    pattern_value: str,
    confidence: float,
) -> None:
    if not domain or not pattern_value:
        raise ValueError("domain and pattern_value are required.")
    if pattern_type not in {"text_phrase", "url_path"}:
        raise ValueError("Unsupported learned signature pattern type.")
    if not 0 <= confidence <= 1:
        raise ValueError("confidence must be between zero and one.")

    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                """
                INSERT INTO blocked_signatures (
                    domain, pattern_type, pattern_value, confidence, approved
                )
                SELECT %s, %s, %s, %s, 0
                FROM DUAL
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM blocked_signatures
                    WHERE domain = %s
                      AND pattern_type = %s
                      AND pattern_value = %s
                )
                """,
                (
                    domain,
                    pattern_type,
                    pattern_value,
                    confidence,
                    domain,
                    pattern_type,
                    pattern_value,
                ),
            )
    finally:
        connection.close()


def mark_quarantine_job_analyzed(job_id: int) -> None:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                """
                UPDATE quarantine_jobs
                SET status = 'analyzed'
                WHERE id = %s AND status = 'pending'
                """,
                (job_id,),
            )
    finally:
        connection.close()


@dataclass
class PersistResult:
    inserted: int = 0
    updated: int = 0     # vaga já existente cujo conteúdo mudou
    unchanged: int = 0   # vaga já existente igual; só renova fetched_at
    duplicates: int = 0  # repetida (outra fonte, mesmo lote ou mesmo conteúdo): não gravada
    by_level: dict = field(default_factory=dict)

    @property
    def saved(self) -> int:
        return self.inserted + self.updated


def _plan_changes(cursor, jobs: list[NormalizedJob]):
    """Decide, para cada vaga, entre inserir, atualizar, renovar ou descartar.

    Níveis de deduplicação: ID externo da fonte, URL canônica, content_hash e
    similaridade (ver deduplication.deduplicator.JobIndex).
    """
    # A descrição só vem nas vagas antigas sem content_hash, para calcular o hash delas
    cursor.execute(
        "SELECT id, source, source_url, external_id, title, company, city, state, content_hash, "
        "IF(COALESCE(content_hash, '') = '', description, NULL) FROM jobs"
    )
    index = JobIndex()
    for row in cursor.fetchall():
        (job_id, source, url, external_id, title, company, city, state, stored_hash,
         description) = row
        stored = SimpleNamespace(
            source=source, source_url=url, external_id=external_id, title=title,
            company=company, description=description, city=city, state=state,
            content_hash=stored_hash or None,
        )
        stored.content_hash = stored_hash or content_hash(stored)
        index.add(entry_for(stored, ref=job_id))

    result = PersistResult()
    inserts, updates, touches = [], [], []

    def duplicate(level: str) -> None:
        result.duplicates += 1
        result.by_level[level] = result.by_level.get(level, 0) + 1

    for job in jobs:
        hit = index.find(job)
        if hit is None:
            inserts.append(job)
            index.add(entry_for(job))
            continue
        level, known = hit
        if known.source != (job.source or "").strip().lower():
            duplicate(level)  # outra fonte já publicou esta vaga
            continue
        if known.ref is None:
            duplicate(level)  # repetida dentro do mesmo lote: vale a primeira
            continue
        if level == LEVEL_SIMILARITY:
            duplicate(level)  # mesmo título/empresa/local com outro ID e outra URL: é repetida
            continue
        new_hash = job.content_hash or content_hash(job)
        if new_hash == known.content_hash:
            touches.append((known.ref, job))
            result.unchanged += 1
            continue
        if index.has_hash(new_hash):
            duplicate(LEVEL_CONTENT_HASH)  # o conteúdo novo já existe em outra vaga
            continue
        updates.append((known.ref, job, new_hash))
        index.rehash(known, new_hash)
    return inserts, updates, touches, result


def get_disabled_source_slugs() -> set[str]:
    """Fontes desligadas no painel. Sem as tabelas da Fase 3 (ou sem banco), nenhuma."""
    try:
        connection = get_db_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT slug FROM scraper_sources WHERE enabled = 0")
                return {row[0] for row in cursor.fetchall()}
        finally:
            connection.close()
    except pymysql.MySQLError:
        return set()


def persist_jobs_to_mysql(
    jobs: list[NormalizedJob], *, raise_on_error: bool = False,
    unverified_urls: set[str] | frozenset[str] = frozenset(),
) -> int:
    """Grava as vagas e devolve quantas foram inseridas ou atualizadas.

    Vaga nova é inserida; vaga existente com conteúdo diferente é atualizada;
    existente e igual só tem fetched_at renovado; repetida é descartada. Por
    padrão o erro só é impresso (o pipeline continua). O worker do painel pede
    raise_on_error para registrar a falha na execução.

    `unverified_urls`: links que nesta rodada não passaram pela checagem de
    disponibilidade (checados há pouco); o cache deles não é renovado, para a
    próxima checagem acontecer no prazo.
    """
    return persist_jobs_detailed(
        jobs, raise_on_error=raise_on_error, unverified_urls=unverified_urls
    ).saved


def persist_jobs_detailed(
    jobs: list[NormalizedJob], *, raise_on_error: bool = False,
    unverified_urls: set[str] | frozenset[str] = frozenset(),
) -> PersistResult:
    result = PersistResult()
    if not jobs:
        print("Nenhuma vaga válida para inserir no MySQL.")
        return result

    target_host = os.getenv("DB_HOST", "127.0.0.1")
    print(f"🔄 Tentando conectar ao MySQL ({target_host})...")
    try:
        connection = get_db_connection()
        try:
            with connection.cursor() as cursor:
                _ensure_schema(cursor)
                inserts, updates, touches, result = _plan_changes(cursor, jobs)
                category_enabled = _write_changes(cursor, inserts, updates, touches)
                cached = [job for job in [*inserts, *(j for _, j, _ in updates),
                                          *(j for _, j in touches)]
                          if str(job.source_url) not in unverified_urls]
                _refresh_url_cache(cursor, cached)
                result.inserted = len(inserts)
                result.updated = len(updates)
            if not category_enabled:
                print(
                    "⚠️ Coluna 'category' ausente: área não gravada no MySQL "
                    "(ver migrations/001_add_jobs_category.sql)."
                )
            print(
                f"✅ MySQL: {result.inserted} novas, {result.updated} atualizadas, "
                f"{result.unchanged} sem mudança, {result.duplicates} duplicadas descartadas."
            )
        finally:
            connection.close()
    except Exception as err:
        print(f"❌ Erro ao conectar/salvar no MySQL: {err}")
        if raise_on_error:
            raise
        return PersistResult()
    return result


def _job_values(job: NormalizedJob) -> tuple:
    return (
        job.apply_url,
        job.title,
        job.company,
        job.description,
        job.work_mode.value if job.work_mode else None,
        job.seniority.value if job.seniority else None,
        job.employment_type.value if job.employment_type else None,
        job.city,
        job.state,
    )


def _write_changes(cursor, inserts, updates, touches) -> bool:
    # A coluna category vem de uma migration manual, não do _ensure_schema
    cursor.execute("SHOW COLUMNS FROM jobs LIKE 'category'")
    has_category = cursor.fetchone() is not None
    category_column = ", category" if has_category else ""
    category_value = ", %s" if has_category else ""
    category_update = "category = VALUES(category)," if has_category else ""

    if inserts:
        cursor.executemany(
            f"""
            INSERT INTO jobs (
                source, source_url, apply_url, external_id, title, company,
                description, work_mode, seniority, employment_type,
                city, state, published_at, fetched_at, content_hash{category_column}
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s{category_value}
            ) ON DUPLICATE KEY UPDATE
                {category_update}
                apply_url = VALUES(apply_url),
                title = VALUES(title),
                company = VALUES(company),
                description = VALUES(description),
                work_mode = VALUES(work_mode),
                seniority = VALUES(seniority),
                employment_type = VALUES(employment_type),
                city = VALUES(city),
                state = VALUES(state),
                fetched_at = VALUES(fetched_at)
            """,
            [
                (
                    job.source, str(job.source_url), job.apply_url,
                    _normalize_external_id(job.external_id), job.title, job.company,
                    job.description,
                    job.work_mode.value if job.work_mode else None,
                    job.seniority.value if job.seniority else None,
                    job.employment_type.value if job.employment_type else None,
                    job.city, job.state, job.published_at, job.fetched_at,
                    job.content_hash or content_hash(job),
                )
                + ((job.category,) if has_category else ())
                for job in inserts
            ],
        )

    if updates:
        category_set = ", category = COALESCE(%s, category)" if has_category else ""
        cursor.executemany(
            "UPDATE jobs SET source_url = %s, external_id = COALESCE(%s, external_id), "
            "apply_url = %s, title = %s, company = %s, description = %s, work_mode = %s, "
            "seniority = %s, employment_type = %s, city = %s, state = %s, "
            f"fetched_at = %s, content_hash = %s{category_set} WHERE id = %s",
            [
                (
                    str(job.source_url), _normalize_external_id(job.external_id),
                    *_job_values(job), job.fetched_at, new_hash,
                    *((job.category,) if has_category else ()), job_id,
                )
                for job_id, job, new_hash in updates
            ],
        )

    if touches:
        category_set = ", category = COALESCE(%s, category)" if has_category else ""
        cursor.executemany(
            f"UPDATE jobs SET fetched_at = %s{category_set} WHERE id = %s",
            [
                (job.fetched_at, *((job.category,) if has_category else ()), job_id)
                for job_id, job in touches
            ],
        )
    return has_category


def _refresh_url_cache(cursor, jobs: list[NormalizedJob]) -> None:
    if not jobs:
        return
    cursor.executemany(
        """
        INSERT INTO scraper_url_cache (
            url_hash, url, domain, status, http_code, fail_count,
            retry_after, updated_at
        ) VALUES (%s, %s, %s, 'processed', 200, 0, NULL, UTC_TIMESTAMP())
        ON DUPLICATE KEY UPDATE
            status = 'processed',
            http_code = VALUES(http_code),
            fail_count = 0,
            retry_after = NULL,
            updated_at = UTC_TIMESTAMP()
        """,
        [
            (hash_url(str(job.source_url)), str(job.source_url),
             urlsplit(str(job.source_url)).hostname)
            for job in jobs
        ],
    )

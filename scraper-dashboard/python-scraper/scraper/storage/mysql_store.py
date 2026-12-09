import os
from concurrent.futures import ThreadPoolExecutor, as_completed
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

from scraper.fetching.http_client import (
    check_github_issue_job_posting,
    check_url_alive,
    hash_url,
)
from scraper.deduplication.deduplicator import content_hash, content_key
from scraper.fetching.job_scope import MAX_JOB_AGE_DAYS
from scraper.models.job import NormalizedJob
from scraper.normalization.job_normalizer import (
    extract_external_apply_url,
    is_github_url,
)

# Ignora falhas transitórias de rede; remove apenas links ou vagas comprovadamente inválidos.
CONFIRMED_DEAD_PREFIXES = (
    "github_issue_not_valid_job",
    "github_issue_closed",
    "soft_404_expired_job",
    "soft_404_title_error",
    "soft_404_no_job_signals",
    "soft_404_thin_or_empty_page",
    "soft_404_learned_signature",
    "soft_404_redirected_to_listing",
    "soft_404_redirected_to_search",
    "soft_404_adzuna_redirect",
    "dead_link_404",
    "dead_link_410",
    "missing_apply_url",
    "invalid_apply_url",
    "github_apply_url_not_allowed",
)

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


def get_db_connection():
    host = os.getenv("DB_HOST", "127.0.0.1")
    if host.lower() == "localhost":
        host = "127.0.0.1"

    port = int(os.getenv("DB_PORT", 3306))
    user = os.getenv("DB_USER", "root")
    password = os.getenv("DB_PASSWORD", "")
    database = os.getenv("DB_NAME", "vagas_nordestinas")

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


def get_blocked_url_hashes() -> set[str]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute("""
                SELECT url_hash
                FROM scraper_url_cache
                WHERE status IN ('processed', 'dead')
                   OR (status = 'quarantine' AND retry_after > UTC_TIMESTAMP())
            """)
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
                WHERE status = 'pending'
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


def _drop_repeated(cursor, jobs: list[NormalizedJob]) -> list[NormalizedJob]:
    """Tira vagas com o mesmo título + empresa + cidade, no lote ou já no banco.

    Uma vaga idêntica à gravada (mesmo content_hash) passa, para ser atualizada.
    """
    cursor.execute("SELECT title, company, city, state, content_hash FROM jobs")
    stored: dict[tuple, set] = {}
    for title, company, city, state, stored_hash in cursor.fetchall():
        row = SimpleNamespace(title=title, company=company, city=city, state=state)
        stored.setdefault(content_key(row), set()).add(stored_hash)

    kept, seen = [], set()
    for job in jobs:
        key = content_key(job)
        if key is not None:
            if key in seen:
                continue
            if key in stored and (job.content_hash or content_hash(job)) not in stored[key]:
                continue
            seen.add(key)
        kept.append(job)
    return kept


def persist_jobs_to_mysql(jobs: list[NormalizedJob]) -> None:
    if not jobs:
        print("Nenhuma vaga válida para inserir no MySQL.")
        return

    target_host = os.getenv("DB_HOST", "127.0.0.1")
    print(f"🔄 Tentando conectar ao MySQL ({target_host})...")
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            jobs = _drop_repeated(cursor, jobs)
            if not jobs:
                print("Nenhuma vaga nova para inserir no MySQL.")
                connection.close()
                return

            # A coluna category vem de uma migration manual, não do _ensure_schema
            cursor.execute("SHOW COLUMNS FROM jobs LIKE 'category'")
            has_category = cursor.fetchone() is not None
            if not has_category:
                print(
                    "⚠️ Coluna 'category' ausente: área não gravada no MySQL "
                    "(ver migrations/001_add_jobs_category.sql)."
                )
            category_column = ", category" if has_category else ""
            category_value = ", %s" if has_category else ""
            category_update = "category = VALUES(category)," if has_category else ""

            sql = f"""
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
                    fetched_at = VALUES(fetched_at);
            """

            records = [
                (
                    job.source,
                    str(job.source_url),
                    job.apply_url,
                    _normalize_external_id(job.external_id),
                    job.title,
                    job.company,
                    job.description,
                    job.work_mode.value if job.work_mode else None,
                    job.seniority.value if job.seniority else None,
                    job.employment_type.value if job.employment_type else None,
                    job.city,
                    job.state,
                    job.published_at,
                    job.fetched_at,
                    job.content_hash or content_hash(job),
                )
                + ((job.category,) if has_category else ())
                for job in jobs
            ]

            cursor.executemany(sql, records)
            cache_records = []
            for job in jobs:
                source_url = str(job.source_url)
                cache_records.append(
                    (
                        hash_url(source_url),
                        source_url,
                        urlsplit(source_url).hostname,
                        "processed",
                        200,
                    )
                )
            cursor.executemany(
                """
                INSERT INTO scraper_url_cache (
                    url_hash, url, domain, status, http_code, fail_count,
                    retry_after, updated_at
                ) VALUES (%s, %s, %s, %s, %s, 0, NULL, UTC_TIMESTAMP())
                ON DUPLICATE KEY UPDATE
                    status = 'processed',
                    http_code = VALUES(http_code),
                    fail_count = 0,
                    retry_after = NULL,
                    updated_at = UTC_TIMESTAMP()
                """,
                cache_records,
            )
            print(f"✅ {len(records)} vagas sincronizadas com sucesso no MySQL!")

        connection.close()
    except Exception as err:
        print(f"❌ Erro ao conectar/salvar no MySQL: {err}")


def _check_stored_row(row: tuple) -> tuple[int, str, str, str | None]:
    """Retorna (id, título, motivo, apply_url inferida) para uma linha salva."""
    job_id, title, source, source_url, apply_url, description = row
    # Adzuna sai somente por idade (cleanup_dead_jobs): abrir os links levaria a
    # bloqueios e limites, que não provam que a vaga acabou.
    if source == "adzuna":
        return job_id, title, "", None
    parts = urlsplit(source_url or "")
    is_github_issue = parts.hostname == "github.com" and "/issues/" in parts.path

    if is_github_issue:
        is_valid_job, issue_reason = check_github_issue_job_posting(source_url)
        if not is_valid_job:
            if issue_reason.startswith(CONFIRMED_DEAD_PREFIXES):
                return job_id, title, issue_reason, None
            return job_id, title, "", None
    elif source_url:
        alive, reason = check_url_alive(source_url, source=source)
        if not alive:
            if reason.startswith(CONFIRMED_DEAD_PREFIXES):
                return job_id, title, reason, None
            return job_id, title, "", None

    target_apply = apply_url
    inferred_apply_url = None
    if (
        is_github_issue
        and description
        and (not target_apply or is_github_url(target_apply))
    ):
        extracted_url = extract_external_apply_url(description)
        if extracted_url:
            target_apply = extracted_url
            inferred_apply_url = extracted_url
    elif (
        not target_apply
        and source in {
            "adzuna",
            "remotive",
            "arbeitnow",
            "greenhouse",
            "ashby",
            "lever",
            "smartrecruiters",
            "workable",
            "breezy",
        }
        and source_url
        and not is_github_url(source_url)
    ):
        target_apply = source_url
        inferred_apply_url = source_url

    if not target_apply:
        return job_id, title, "missing_apply_url", None

    try:
        apply_parts = urlsplit(target_apply)
    except ValueError:
        return job_id, title, "invalid_apply_url", None
    if apply_parts.scheme not in ("http", "https") or not apply_parts.hostname:
        return job_id, title, "invalid_apply_url", None
    if is_github_url(target_apply):
        return job_id, title, "github_apply_url_not_allowed", None

    if target_apply and target_apply != source_url:
        alive, reason = check_url_alive(target_apply, require_job_posting=False)
        if not alive and reason.startswith(CONFIRMED_DEAD_PREFIXES):
            return job_id, title, f"apply_{reason}", None
        if not alive:
            return job_id, title, "", None

    return job_id, title, "", inferred_apply_url


def _is_confirmed_dead_reason(reason: str) -> bool:
    if reason.startswith("apply_"):
        reason = reason[len("apply_"):]
    return reason.startswith(CONFIRMED_DEAD_PREFIXES)


def cleanup_dead_jobs(max_workers: int = 10) -> None:
    """Revalida vagas antigas e remove apenas casos comprovadamente inválidos."""
    print("🧹 Verificando vagas antigas no MySQL para limpeza...")
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            _ensure_schema(cursor)
            cursor.execute(
                "SELECT id, title, source, source_url, apply_url, description FROM jobs"
            )
            rows = cursor.fetchall()

            if not rows:
                print("Nenhuma vaga no banco para revalidar.")
                return

            dead_ids: list[int] = []
            apply_url_updates: list[tuple[str, int]] = []
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [executor.submit(_check_stored_row, row) for row in rows]
                for future in as_completed(futures):
                    job_id, title, reason, inferred_apply_url = future.result()
                    if _is_confirmed_dead_reason(reason):
                        dead_ids.append(job_id)
                        print(f"🗑️ Removendo vaga expirada [{job_id}] '{title}': {reason}")
                    elif inferred_apply_url:
                        apply_url_updates.append((inferred_apply_url, job_id))

            if apply_url_updates:
                cursor.executemany(
                    "UPDATE jobs SET apply_url = %s WHERE id = %s",
                    apply_url_updates,
                )
            if dead_ids:
                placeholders = ", ".join(["%s"] * len(dead_ids))
                cursor.execute(f"DELETE FROM jobs WHERE id IN ({placeholders})", dead_ids)
                print(f"✅ Limpeza concluída: {len(dead_ids)} vagas mortas removidas.")
            else:
                print("✅ Limpeza concluída: nenhuma vaga expirada encontrada no banco.")

            cursor.execute(
                "DELETE FROM jobs WHERE source = 'adzuna' AND "
                "COALESCE(published_at, fetched_at) < "
                "DATE_SUB(UTC_TIMESTAMP(), INTERVAL %s DAY)",
                (MAX_JOB_AGE_DAYS,),
            )
            print(f"🗑️ Vagas da Adzuna com mais de {MAX_JOB_AGE_DAYS} dias: {cursor.rowcount} removidas.")

        connection.close()
    except Exception as err:
        print(f"❌ Erro durante a limpeza de vagas no MySQL: {err}")
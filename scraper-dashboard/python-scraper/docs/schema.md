# Schema do MySQL

Fonte: `scraper/storage/mysql_store.py` (`_ensure_schema`) e `migrations/`. O
scraper cria sozinho as tabelas da coluna "Origem = código". As migrations são
**manuais**, aplicadas uma única vez no banco real; sem elas o `main.py` e o
GitHub Actions continuam rodando.

| Tabela | Origem | Para que serve |
|---|---|---|
| `jobs` | código | Vagas publicadas (lidas pelo site) |
| `scraper_url_cache` | código | Memória de URLs: processada, morta ou em quarentena |
| `quarantine_jobs` | código | Páginas ambíguas aguardando análise ou revisão |
| `blocked_signatures` | código | Assinaturas de "vaga encerrada" aprendidas (shadow mode) |
| `scraper_sources` | migration 002 | Fontes e se estão ligadas no painel |
| `scraper_runs` | migration 002 | Fila e histórico de execuções |
| `render_requests` | migration 003 | Fila do worker de renderização (Playwright) |

A migration 001 acrescenta `jobs.category`. A migration 004 acrescenta colunas em
`scraper_runs` (retry) e `quarantine_jobs` (score de qualidade); sem ela tudo continua
funcionando, só sem retry automático e sem a faixa de revisão por score.

## jobs

| Coluna | Tipo | Observação |
|---|---|---|
| id | INT PK | |
| source | VARCHAR(50) | slug da fonte |
| source_url | TEXT | link da vaga |
| apply_url | TEXT NULL | link direto de candidatura |
| external_id | VARCHAR(255) NULL | id na fonte |
| title | VARCHAR(255) | |
| company | VARCHAR(255) NULL | |
| description | LONGTEXT NULL | |
| work_mode / seniority / employment_type | VARCHAR(50) NULL | enums normalizados |
| city / state | VARCHAR(100) NULL | |
| category | VARCHAR(50) NULL | migration 001 |
| published_at | DATETIME NULL | data de publicação na fonte |
| fetched_at | DATETIME | última vez que o scraper viu a vaga (renovada a cada coleta; o site esconde vagas com mais de 45 dias) |
| content_hash | VARCHAR(64) UNIQUE NULL | título, empresa, descrição, cidade, estado |
| created_at | DATETIME | |

## scraper_url_cache
`url_hash` (PK, sha256 da URL), `url`, `domain`, `status` (`processed`, `dead`,
`quarantine`), `http_code`, `fail_count`, `retry_after`, `updated_at`.
Para 404/410 o status é `dead` e permanente; erros temporários esperam 24 h, 7 d
e 30 d.

## quarantine_jobs
`id`, `source`, `url`, `domain`, `quarantine_reason`, `clean_text` (trecho da
página), `status` (`pending`, `analyzed`, `approved`, `rejected`), `created_at`.
Migration 004: `quality_score` (SMALLINT) e `job_json` (LONGTEXT, a vaga já
normalizada). Com `quarantine_reason = 'quality_review'` o item é uma vaga com
score de 50 a 74 aguardando revisão; aprovar publica o `job_json`, sem baixar a
página nem chamar o Gemini. O worker de assinaturas ignora esses itens.

## blocked_signatures
`id`, `domain`, `pattern_type` (`text_phrase`, `url_path`), `pattern_value`,
`confidence`, `approved` (0 = shadow mode, 1 = vale), `created_at`.

## scraper_sources (migration 002)
`slug` (PK), `name`, `enabled`, `updated_at`. Inclui as 20 fontes da allowlist (14 na
migration 002 e 6 na 005).

## scraper_runs (migration 002)
`id`, `kind` (`source` ou `approve`), `source`, `target_id` (id em
`quarantine_jobs`), `status` (`queued`, `running`, `succeeded`, `failed`),
`requested_at`, `started_at`, `finished_at`, `found`, `valid`, `invalid`,
`saved`, `error`, `retry_of`.
Migration 004: `retry_count` (0 = original, 1 a 3 = tentativa automática),
`run_after` (a execução só começa depois desta hora, UTC) e `transient` (1 quando
a falha foi de rede, timeout, 429, 5xx ou banco fora). Índice `(status, run_after)`.

## render_requests (migration 003)
`id`, `url`, `url_hash`, `status` (`queued`, `running`, `done`, `blocked`,
`failed`, `timeout`), `requested_at`, `started_at`, `finished_at`,
`http_status`, `reason`, `html` (MEDIUMTEXT).

## Tabelas do backend do site (fora do scraper)
`job_embeddings`, `candidate_embeddings`, `match_runs` e `match_explanations` são
criadas pelo backend (`next-app/backend`) e apontam para `jobs.id` com
`ON DELETE CASCADE`.

-- Fase 3: painel de controle (fontes, fila e histórico de execuções).
-- Aplicar manualmente, uma única vez, no banco do portal. O main.py e o GitHub
-- Actions funcionam sem estas tabelas: sem elas, todas as fontes rodam.

CREATE TABLE IF NOT EXISTS scraper_sources (
    slug VARCHAR(50) NOT NULL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    enabled TINYINT(1) NOT NULL DEFAULT 1,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT IGNORE INTO scraper_sources (slug, name) VALUES
    ('adzuna', 'Adzuna'),
    ('remotive', 'Remotive'),
    ('arbeitnow', 'Arbeitnow'),
    ('greenhouse', 'Greenhouse'),
    ('ashby', 'Ashby'),
    ('lever', 'Lever'),
    ('smartrecruiters', 'SmartRecruiters'),
    ('workable', 'Workable'),
    ('breezy', 'Breezy HR'),
    ('ats_discovery', 'Descoberta de ATS (Serper + Gemini)'),
    ('jooble', 'Jooble'),
    ('serpapi', 'SerpApi'),
    ('loopcv', 'LoopCV'),
    ('theirstack', 'TheirStack');

-- Fila e histórico ao mesmo tempo: uma linha por pedido de execução.
-- kind = 'source' (coletar uma fonte) ou 'approve' (aprovar um item da
-- quarentena; target_id é o id em quarantine_jobs).
CREATE TABLE IF NOT EXISTS scraper_runs (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    kind VARCHAR(16) NOT NULL,
    source VARCHAR(50) NULL,
    target_id BIGINT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'queued',
    requested_at DATETIME NOT NULL,
    started_at DATETIME NULL,
    finished_at DATETIME NULL,
    found INT NOT NULL DEFAULT 0,
    valid INT NOT NULL DEFAULT 0,
    invalid INT NOT NULL DEFAULT 0,
    saved INT NOT NULL DEFAULT 0,
    error TEXT NULL,
    retry_of BIGINT NULL,
    INDEX idx_scraper_runs_status (status, id),
    INDEX idx_scraper_runs_source (source, status),
    INDEX idx_scraper_runs_target (kind, target_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

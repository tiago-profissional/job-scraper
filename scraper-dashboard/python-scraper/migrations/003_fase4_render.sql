-- Fase 4: fila do worker de renderização (Playwright, só como reserva do httpx).
-- Aplicar manualmente, uma única vez, no banco do portal. O main.py, o painel e o
-- GitHub Actions funcionam sem esta tabela: sem ela, nada é renderizado.
--
-- status: queued -> running -> done | blocked | failed | timeout
-- blocked = login, CAPTCHA, desafio anti-bot, HTTP 401/403/429 (nunca contornado).

CREATE TABLE IF NOT EXISTS render_requests (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    url VARCHAR(2048) NOT NULL,
    url_hash CHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'queued',
    requested_at DATETIME NOT NULL,
    started_at DATETIME NULL,
    finished_at DATETIME NULL,
    http_status INT NULL,
    reason VARCHAR(255) NULL,
    html MEDIUMTEXT NULL,
    INDEX idx_render_requests_status (status, id),
    INDEX idx_render_requests_hash (url_hash, status, finished_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

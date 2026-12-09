-- Área da vaga (Tecnologia, Saúde, Vendas, ..., Outros).
-- Aplicar manualmente, uma única vez, no banco do portal.
-- O scraper funciona sem a coluna; só não grava a área no MySQL.
ALTER TABLE jobs
    ADD COLUMN category VARCHAR(50) NULL,
    ADD INDEX idx_jobs_category (category);

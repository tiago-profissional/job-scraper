-- Fase 2: retry automático das execuções e score de qualidade.
-- Aplicar manualmente, uma única vez, no banco do portal (depois da 002).
-- Sem esta migration o scraper e o painel continuam funcionando, só que sem
-- retry automático e sem o filtro de score de qualidade.
--
-- scraper_runs.retry_count : 0 = execução original; 1 a 3 = tentativas automáticas
-- scraper_runs.run_after   : a execução só começa depois desta hora (UTC)
-- scraper_runs.transient   : 1 = a falha foi de rede, timeout, 429, 5xx ou banco fora
-- quarantine_jobs.quality_score / job_json: vaga com score de 50 a 74 aguardando revisão

ALTER TABLE scraper_runs
    ADD COLUMN retry_count TINYINT NOT NULL DEFAULT 0,
    ADD COLUMN run_after DATETIME NULL,
    ADD COLUMN transient TINYINT(1) NOT NULL DEFAULT 0,
    ADD INDEX idx_scraper_runs_due (status, run_after);

ALTER TABLE quarantine_jobs
    ADD COLUMN quality_score SMALLINT NULL,
    ADD COLUMN job_json LONGTEXT NULL;

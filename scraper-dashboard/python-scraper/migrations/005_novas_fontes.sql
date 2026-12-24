-- Fontes novas no painel. Aplicar manualmente, uma única vez, depois da 002.
-- Sem esta migration as fontes rodam no main.py, mas não aparecem no painel.

INSERT IGNORE INTO scraper_sources (slug, name) VALUES
    ('github_vagas', 'GitHub (backend-br e frontendbr)'),
    ('jobicy', 'Jobicy'),
    ('remoteok', 'Remote OK'),
    ('himalayas', 'Himalayas'),
    ('weworkremotely', 'We Work Remotely'),
    ('quickin', 'Quickin');

# ADR 0004: allowlist de fontes e de domínios

Status: Implementado

## Decisão
- **Fontes**: só rodam as 20 fontes de `ADAPTER_CLASSES`, que são as mesmas da
  tabela `scraper_sources` (migrations 002 e 005). O painel liga e desliga cada uma.
- **Domínios das vagas**: `ALLOWED_DOMAINS` (`job_validator.py`) define, por
  fonte, em quais domínios o link da vaga pode estar. Fontes agregadoras
  (`jooble`, `serpapi`, `loopcv`, `theirstack`) usam `*`.
- **Descoberta e aprovação por IA**: só HTTPS em `ALLOWED_DISCOVERY_DOMAINS`,
  conferido antes de cada requisição e depois de cada redirecionamento.
- **Navegador (Playwright)**: só `RENDER_DOMAINS`, subconjunto da lista acima.

A lista completa está em [../allowlist-fontes.md](../allowlist-fontes.md), e um
teste (`tests/test_docs.py`) confere que ela bate com o código.

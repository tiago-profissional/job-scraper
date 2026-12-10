# ADR 0005: fila de execuções e retry automático só para erro transitório

Status: Proposta

## Estado atual
- A fila existe: `scraper_runs` (migration 002), com worker único por banco.
- O retry é manual (`POST /runs/{id}/retry`).
- Várias fontes capturam o erro de rede e devolvem lista vazia, então a execução
  aparece como "sucesso" com 0 vagas.

## Decisão (a implementar na Fase 2, migration 004)
- Erro **transitório** (rede, timeout, HTTP 429, 5xx, banco fora) gera nova
  tentativa automática em **5 min, 30 min e 2 h**, no máximo 3 retries.
- Erro **permanente** (chave inválida, HTTP 4xx fora o 429, dado inválido) não
  tem retry.
- Uma fonte que falha por erro de rede deve **levantar o erro**, em vez de
  devolver lista vazia, para a execução aparecer como falha.
- O `main.py` (GitHub Actions) continua isolando a falha de cada fonte.

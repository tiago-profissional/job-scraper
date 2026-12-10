# ADR 0005: fila de execuções e retry automático só para erro transitório

Status: Implementado

## Decisão
- Erro **transitório** (rede, timeout, HTTP 429 e 408, 5xx, banco fora) gera nova
  tentativa automática em **5 min, 30 min e 2 h**, no máximo 3 retries.
- Erro **permanente** (chave inválida, HTTP 4xx fora 408/429, dado inválido,
  tabela ausente) não tem retry.
- Uma fonte que falha por erro de rede **registra o erro** (em vez de devolver
  lista vazia) e a execução aparece como falha, não como "sucesso com 0 vagas".
- O `main.py` (GitHub Actions) continua isolando a falha de cada fonte e lista as
  que falharam no fim.

## Como funciona
- `scraper/errors.py` decide o que é transitório (`is_transient`, segue a cadeia
  `raise ... from ...`).
- Os adaptadores e clientes HTTP chamam `record_transient_error` quando a rede
  falha; o pipeline devolve isso em `SourceResult.transient_errors`.
- O worker grava o que foi coletado antes da falha, marca a execução como
  `failed` com `transient = 1` e cria **uma nova linha** em `scraper_runs`
  (`retry_of`, `retry_count`, `run_after = agora + atraso`). O worker só pega
  execuções cujo `run_after` já passou.
- Não agenda: sem migration 004, limite de 3 atingido, fonte desligada, item da
  quarentena já resolvido ou outra execução do mesmo alvo na fila.
- Uma ação manual (rodar a fonte, aprovar, rejeitar, repetir) substitui a
  tentativa automática ainda agendada, sem erro 409.
- O texto do erro da execução informa "Nova tentativa N/3 em X min".

## Sem a migration 004
Tudo funciona como antes (retry só manual). As colunas são detectadas em tempo
de execução (`mysql_store.has_column`, com cache; a ausência é conferida de novo
a cada minuto).

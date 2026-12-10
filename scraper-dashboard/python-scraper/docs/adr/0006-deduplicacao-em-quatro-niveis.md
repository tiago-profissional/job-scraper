# ADR 0006: deduplicação em quatro níveis

Status: Parcial

## Decisão
Uma vaga nova é comparada com as já gravadas, nesta ordem:
1. **ID externo** (`source` + `external_id`);
2. **URL canônica** (sem parâmetros de rastreio, sem barra final, em minúsculas);
3. **hash de conteúdo** (título, empresa, descrição, cidade, estado);
4. **similaridade** (mesma empresa e local, título muito parecido).

Ao achar a vaga: se o conteúdo mudou, ela é **atualizada**; se não mudou, só é
marcada como vista de novo. Nunca vira linha nova.

## Estado atual
- JSON (`deduplicator.merge_jobs`): níveis 1, 2 e 3 (e título+empresa+local).
- MySQL: só o hash de conteúdo (índice único). Vaga alterada não é atualizada e
  o mesmo ID externo com texto diferente duplica. Falta nível 4.
- A completar na Fase 2.

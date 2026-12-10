# ADR 0010: o backend do site lê o MySQL que o scraper grava

Status: Implementado

## Decisão
O backend do site (FastAPI, `next-app/backend`, repositório próprio) lê a tabela
`jobs` que o scraper grava, sem cópia nem fila intermediária. Uma vaga só aparece
na listagem se estiver **ativa**: vista pelo scraper nos últimos 45 dias (UTC, no
próprio SQL) e com `source_url` HTTP(S). A condição fica num único lugar
(`app/repositories/jobs.py::ACTIVE_JOB_CONDITION`) e vale para listagem, contagem,
busca por ID, filtros e áreas. Vagas novas aparecem sem duplicar, alteradas são
atualizadas pelo scraper (ADR 0006) e expiradas deixam de ser listadas.

## Como as peças se encaixam
- O scraper renova `fetched_at` toda vez que reencontra a vaga e a atualiza no
  mesmo `id` quando o texto muda; o backend nunca escreve em `jobs`.
- Uma vaga que a fonte parou de listar envelhece e sai do site em 45 dias; a
  verificação diária do scraper (`verify_jobs`) pode removê-la antes (404/410).
- Endpoints: `GET /jobs` (filtros, paginação, `total`), `GET /jobs/{id}`
  (descrição completa; 404 para inexistente ou expirada) e `GET /jobs/areas`.
- A tabela `jobs` não tem `status` nem `is_active`; se surgir uma, a condição
  única é o lugar de excluí-la.
- O portal Next.js continua lendo `jobs` direto, com a regra dele; não foi alterado.

## Teste de ponta a ponta
`tests/test_e2e_scraper_to_backend.py` (repositório do backend): roda o pipeline e a
gravação reais do scraper num banco temporário (processo separado, rede desligada) e
confere pela API do backend: novas aparecem, repetir não duplica nem troca ids,
alterada é atualizada no mesmo id, expirada some (404) e reaparece ao ser reencontrada.

# ADR 0010: o backend do site lê o MySQL que o scraper grava

Status: Proposta

## Decisão (a implementar na Fase 5)
O backend do site (FastAPI, `next-app/backend`) lê a tabela `jobs` que o scraper
grava, sem cópia nem fila intermediária. Uma vaga só aparece na listagem se
estiver **ativa**: vista pelo scraper nos últimos 45 dias e com URL HTTP(S).
A condição fica num único lugar do repositório de vagas e vale para listagem,
busca por ID e explicações. Vagas novas aparecem sem duplicar, alteradas são
atualizadas pelo scraper (ADR 0006) e expiradas deixam de ser listadas.

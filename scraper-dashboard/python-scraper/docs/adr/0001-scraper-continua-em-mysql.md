# ADR 0001: o scraper continua em MySQL

Status: Implementado

## Contexto
O scraper grava as vagas em MySQL (`jobs`, mais tabelas de cache, quarentena e
fila). O site lê o mesmo banco. O GitHub Actions e o painel local usam o mesmo
conjunto de variáveis `DB_*`.

## Decisão
O MySQL continua sendo o único armazenamento do scraper. Não entram outro banco,
fila externa (Redis, RabbitMQ) nem serviço de busca. A fila de execuções é uma
tabela (`scraper_runs`), e a trava de worker usa `GET_LOCK` do próprio MySQL.

## Consequências
- Uma única fonte da verdade, já usada pelo site.
- Migrations são arquivos SQL em `migrations/`, aplicados à mão no banco real.
  As tabelas novas são opcionais: sem elas o `main.py` e o GitHub Actions
  continuam funcionando.
- Os JSONs em `data/` são cópia local de auditoria, não fonte de dados.

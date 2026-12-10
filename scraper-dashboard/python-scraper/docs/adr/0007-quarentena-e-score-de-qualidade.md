# ADR 0007: quarentena e score de qualidade

Status: Implementado

## Decisão
- **Quarentena**: páginas ambíguas (sem sinais de vaga ou vazias) vão para
  `quarantine_jobs`; o worker de assinaturas aprende padrões em "shadow mode"
  (`approved = 0`) e o painel permite aprovar ou rejeitar.
- **Score de qualidade** (0 a 100, `scraper/quality.py`), depois da validação:
  - 75 ou mais: publica;
  - 50 a 74: vai para revisão (quarentena, motivo `quality_review`, com
    `quality_score` e a vaga em `job_json`);
  - abaixo de 50: rejeita.
- Critérios (pontos): descrição 25, localização 20, empresa 15, título 10, link da
  vaga 10, atributos (modelo de trabalho 5, senioridade 3, tipo de contrato 1,
  área 1) 10, link de candidatura 5, data de publicação 5.

## Calibração (dados reais de `data/processed/jobs.json`, 2001 vagas)
Publica 1564, revisão 436 (todas do Arbeitnow, sem data de publicação e, em parte,
sem modelo de trabalho), rejeita 1. Os pesos são o ponto de partida; ajustar com o
uso (👤 etapa 26 de `steps2`).

## Revisão no painel
`GET /jobs/staging` traz `reason` e `quality_score`. Aprovar um item
`quality_review` publica o `job_json` sem baixar a página e sem Gemini; rejeitar
tira o item da fila e marca a URL como `dead`.

## Sem a migration 004
A faixa de revisão não tem onde guardar a vaga e é **publicada** (aviso no log);
a rejeição abaixo de 50 continua valendo.

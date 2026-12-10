# ADR 0006: deduplicação em quatro níveis

Status: Implementado

## Decisão
Uma vaga nova é comparada com as já gravadas, nesta ordem
(`deduplication.deduplicator.JobIndex`):
1. **ID externo** (`source` + `external_id`);
2. **URL canônica** (sem parâmetros de rastreio, sem barra final, em minúsculas);
3. **hash de conteúdo** (título, empresa, descrição, cidade, estado);
4. **similaridade**: mesma empresa, cidade e estado, e título igual ou com
   semelhança de 92 % ou mais. Títulos que diferem em nível ou senioridade
   (`I`/`II`, júnior/pleno/sênior, números) nunca são considerados iguais.

## O que acontece ao achar a vaga (`mysql_store.persist_jobs_to_mysql`)
- Mesma fonte, níveis 1 e 2, conteúdo mudou: a linha é **atualizada** no lugar.
- Mesma fonte, conteúdo igual: só `fetched_at` é renovado (a vaga não expira).
- Outra fonte já publicou a vaga (níveis 1 a 4), ou o nível 4 acertou na mesma
  fonte com outro ID e outra URL, ou repetida no lote: **descartada**.
- Atualização que colidiria com o hash de outra vaga: descartada.
- Nunca vira linha nova.

## Pontos de atenção
- A checagem de disponibilidade do link não é refeita para vagas cujo link foi
  conferido nas últimas 72 h (`get_recently_verified_url_hashes`); passado esse
  prazo o link é conferido de novo, e uma vaga que morreu deixa de ter
  `fetched_at` renovado e sai do site em 45 dias (além da verificação diária).
- O ATS discovery não revê URLs já gravadas: essas vagas saem do site 45 dias
  depois de descobertas, a menos que a verificação diária as tenha removido antes.

# ADR 0007: quarentena e score de qualidade

Status: Parcial

## Decisão
- **Quarentena**: páginas ambíguas (sem sinais de vaga ou vazias) vão para
  `quarantine_jobs`; o worker de assinaturas aprende padrões em "shadow mode"
  (`approved = 0`) e o painel permite aprovar ou rejeitar.
- **Score de qualidade** (0 a 100) calculado por vaga:
  - 75 ou mais: publica;
  - 50 a 74: vai para revisão (quarentena, motivo `quality_review`);
  - abaixo de 50: rejeita.

## Estado atual
- Quarentena e painel: implementados.
- Score de qualidade: não existe; a validação é binária (`validate_job`).
  A completar na Fase 2.

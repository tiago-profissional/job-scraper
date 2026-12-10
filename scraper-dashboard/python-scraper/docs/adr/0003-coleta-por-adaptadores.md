# ADR 0003: coleta por adaptadores e pipeline compartilhado

Status: Implementado

## Decisão
Cada fonte é um adaptador (`scraper/sources/`, interface `JobSourceAdapter`:
`discover`, `fetch`, `parse`). O processamento (`scraper/pipeline.py`:
`process_source`) normaliza, valida e grava o JSON bruto, e é o mesmo para o
`main.py` e para o worker do painel. A ordem das fontes está em
`ADAPTER_CLASSES`.

## Consequências
- Incluir uma fonte é criar um adaptador e registrá-lo em `ADAPTER_CLASSES`, na
  allowlist (ADR 0004) e na migration de fontes.
- Falha de uma fonte não deve derrubar as outras (ver ADR 0005 sobre como a
  falha é sinalizada).

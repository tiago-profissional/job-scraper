# Decisões de arquitetura (ADRs)

Cada ADR tem uma linha `Status:` com um destes valores:

- **Implementado**: está no código e coberto por testes.
- **Parcial**: parte está no código; o que falta está descrito no próprio ADR.
- **Proposta**: decidido no papel, ainda sem código.

O quadro por fase está em [../status-fases.md](../status-fases.md).

| ADR | Decisão | Status |
|---|---|---|
| [0001](0001-scraper-continua-em-mysql.md) | O scraper continua em MySQL | Implementado |
| [0002](0002-arquitetura-python-mantida.md) | Arquitetura atual em Python mantida; NestJS e Next.js não adotados | Implementado |
| [0003](0003-coleta-por-adaptadores.md) | Coleta por adaptadores e pipeline compartilhado | Implementado |
| [0004](0004-allowlist-de-fontes-e-dominios.md) | Allowlist de fontes e de domínios | Implementado |
| [0005](0005-fila-e-retry-automatico.md) | Fila de execuções e retry automático só para erro transitório | Implementado |
| [0006](0006-deduplicacao-em-quatro-niveis.md) | Deduplicação em quatro níveis | Implementado |
| [0007](0007-quarentena-e-score-de-qualidade.md) | Quarentena e score de qualidade | Implementado |
| [0008](0008-painel-de-controle-fastapi.md) | Painel de controle em FastAPI | Implementado |
| [0009](0009-playwright-so-como-fallback.md) | Playwright só como reserva do httpx | Implementado |
| [0010](0010-backend-do-site-le-o-mysql-do-scraper.md) | O backend do site lê o MySQL que o scraper grava | Implementado |

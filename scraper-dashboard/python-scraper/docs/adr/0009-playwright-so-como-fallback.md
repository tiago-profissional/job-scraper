# ADR 0009: Playwright só como reserva do httpx

Status: Implementado

## Decisão
O httpx é sempre a primeira tentativa. O navegador só é usado para domínios
dinâmicos (`RENDER_DOMAINS`, hoje `ashbyhq.com`, confirmado: o httpx recebe 89
caracteres) quando o texto da página é curto. Roda em worker separado
(`python -m scraper.render.worker`), com limites de páginas simultâneas, tempo
por página e páginas por execução, e nunca contorna login, CAPTCHA ou bloqueio.
Sem o worker, tudo segue como antes. Inhire e Solides ficam de fora até serem
confirmados.

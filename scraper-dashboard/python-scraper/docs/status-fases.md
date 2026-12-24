# Status das fases

Legenda: ✅ pronto e testado · ⚠️ parcial · ❌ falta · 👤 depende de uma pessoa.
Comparado com o código e com o arquivo `steps2` (etapas 19 a 26 da Fase 2 de
descoberta com IA). Atualizado em cada fase.

Branches (cada uma parte da anterior): `feat/adzuna-nordeste` → `feat/fase3-painel`
→ `feat/fase4-playwright` → `feat/fase0-arquitetura` → `feat/fase1-idempotencia`
→ `feat/fase2-fila-retry` → `feat/fase5-backend` (no repositório do backend).

## Fase 0: arquitetura, schema, allowlist, ADRs e diagramas
| Item | Status |
|---|---|
| ADRs em `docs/adr` (implementado x proposta marcados) | ✅ |
| Schema documentado (`docs/schema.md`) | ✅ |
| Allowlist de fontes e domínios (`docs/allowlist-fontes.md`) | ✅ conferida por teste |
| Diagramas (`docs/diagramas.md`, Mermaid) | ✅ |
| Registro: scraper continua em MySQL; Python mantido; NestJS e Next.js não adotados | ✅ ADR 0001 e 0002 |

## Fase 1: coleta idempotente
| Item | Status |
|---|---|
| 14 fontes por adaptador, pipeline compartilhado | ✅ |
| `main.py` duas ou mais vezes: MySQL, cache de URLs, JSON bruto e JSON processado não duplicam | ✅ `tests/test_idempotent_collection.py` |
| Ordem diferente, parâmetros de rastreio na URL, mesma vaga em duas fontes ou repetida no lote | ✅ |
| JSON bruto: fonte cujo id não é `id` (ex.: Arbeitnow, `slug`) acumulava cópias quando o payload mudava | ✅ corrigido (`persist_raw` usa o id do adaptador, depois a URL) |
| Nova gravação depois de uma falha ao gravar no MySQL | ✅ |
| Verificação diária das vagas (remove 404/410/encerrada, trava de 20 %) | ✅ |
| Vaga alterada atualizada no MySQL; mesmo ID externo com texto diferente | ✅ feito na Fase 2 (deduplicação) |

## Fase 2: fila, retry, deduplicação, quarentena e score
| Item | Status |
|---|---|
| Fila de execuções (`scraper_runs`) e worker único | ✅ |
| Retry automático 5 min / 30 min / 2 h, só erro transitório (migration 004) | ✅ `tests/test_retry_queue.py` (limite de 3, permanente não repete, sem a migration funciona) |
| Fontes que engoliam erro de rede e apareciam como sucesso | ✅ corrigido nas 14 fontes (`tests/test_transient_sources.py`, `tests/test_errors.py`) |
| Deduplicação no MySQL: ID externo, URL canônica, hash e similaridade | ✅ `tests/test_dedup_levels.py` |
| Vaga alterada atualizada; vaga igual só renova `fetched_at`; ID externo igual não duplica | ✅ |
| Vaga já publicada deixou de ser recusada na rodada seguinte (cache `processed` bloqueava a revalidação) | ✅ corrigido; link conferido de novo a cada 72 h |
| Quarentena (`quarantine_jobs`, assinaturas em shadow mode) | ✅ |
| Score de qualidade (75+ publica, 50–74 revisão, <50 rejeita) e revisão no painel | ✅ `tests/test_quality.py`, `tests/test_quality_gate.py` |
| `steps2` etapas 19 a 25 (cache, assinaturas, Circuit Breaker, learner, extrator, descoberta, integração) | ✅ código e testes com mocks; `python -m scraper.sources.ats_discovery` criado (usa chaves reais; não foi executado por mim) |
| `steps2` etapa 25: GitHub Secrets `GEMINI_API_KEY` e `SERPER_API_KEY` | 👤 o workflow os usa; só você confirma que existem |
| `steps2` etapa 26: calibração de 5 a 7 dias e `approved = 1` | 👤 |
| Calibração dos pesos do score com o uso real | 👤 (ver ADR 0007) |

## Fase 3: controle em FastAPI e painel
| Item | Status |
|---|---|
| API (fontes, execuções, fila, quarentena, métricas) e tela `/admin` | ✅ |
| Token, `127.0.0.1`, sem segredos nos logs | ✅ |
| Aprovar/rejeitar quarentena; falha mantém pendente | ✅ |
| Aprovação real com o Gemini | 👤 a chave do `.env` foi rejeitada (401) |

## Fase 4: Playwright só como fallback
| Item | Status |
|---|---|
| Worker separado, limites de tempo e de páginas simultâneas | ✅ |
| Só domínios permitidos; sem burlar login, CAPTCHA ou bloqueio | ✅ |
| Fallback na descoberta e na aprovação manual | ✅ |
| Inhire e Solides | ❌ sem URL real para confirmar |

## Fase 5: backend do site
| Item | Status |
|---|---|
| Backend localizado (`next-app/backend`, FastAPI, repositório próprio; branch `feat/fase5-backend-vagas`) | ✅ |
| Listagem (filtros, busca, paginação), busca por ID, áreas; só vagas ativas (45 dias em UTC, URL HTTP/HTTPS), condição única | ✅ 31 testes no banco temporário |
| Novas sem duplicar, alteradas atualizadas, expiradas fora da listagem | ✅ teste de ponta a ponta com o scraper real |
| Teste de ponta a ponta (scraper → MySQL temporário → API do backend) | ✅ `tests/test_e2e_scraper_to_backend.py` (precisa de `SCRAPER_APP_DIR` e `SCRAPER_PYTHON`) |
| Top 5 com embeddings (`matching_service`) usando esse repositório | ❌ fora do escopo pedido; só o repositório de vagas foi feito |
| Currículo/`RESUME_TABLE` no repositório | ❌ fora do escopo pedido |
| `google-genai` não está no `requirements.txt` do backend, mas `embedding_service` o importa | 👤 acrescentar ao requirements |

## Fora do alcance do código (👤)
- Chave válida do Gemini no `.env` (a atual retorna 401).
- Migrations 002, 003, 004 e 005 no banco real (nunca aplicadas por mim).
- GitHub Secrets e calibração (`steps2` etapas 25 e 26).

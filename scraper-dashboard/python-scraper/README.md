# Scraper Python

English documentation: [`README.en.md`](./README.en.md).

Pipeline que coleta vagas de tecnologia, converte os dados das fontes para um formato comum, valida os registros e os salva em JSON e MySQL.

## Recursos

- **Coleta Multi-fonte**: Suporte extensível via adaptadores para Adzuna, Remotive, Arbeitnow, Greenhouse, Ashby, Lever, SmartRecruiters, Workable, Breezy HR, Jooble, SerpApi, LoopCV e TheirStack.
- **Normalização Automática**: Padronização de títulos, modalidades de trabalho (`remote`, `hybrid`, `onsite`), senioridade, tecnologias e datas em UTC.
- **Validação Rígida**: Filtro automático de registos sem título, empresa, descrição válida ou com URLs fora dos domínios autorizados.
- **Deduplicação Inteligente**: Fusão em memória com algoritmo de chave primária composta (Fonte + ID externo, URL canónica sem parâmetros de rastreio `utm_*` e Hash SHA-256 do conteúdo).
- **Armazenamento Seguro (Atomic JSON)**: Persistência transacional que impede a corrupção de ficheiros em caso de falhas durante a escrita.
- **Resiliência e Paginação**: Suporte nativo a *exponential backoff*, *retries* automáticos para erros HTTP 429/5xx e limite configurável de páginas.

O `main.py` executa estes adaptadores:

| Fonte | Identificador | Observações |
| --- | --- | --- |
| Adzuna | `adzuna` | Busca vagas no Brasil; requer `ADZUNA_APP_ID` e `ADZUNA_APP_KEY`. |
| Remotive | `remotive` | Busca vagas da categoria de desenvolvimento de software. |
| Arbeitnow | `arbeitnow` | Consulta a API pública de vagas. |
| Greenhouse | `greenhouse` | Consulta vagas públicas. |
| Ashby | `ashby` | Consulta vagas públicas. |
| Lever | `lever` | Consulta quadros públicos sem chave. |
| SmartRecruiters | `smartrecruiters` | Consulta vagas públicas; carrega detalhes oficiais para obter a descrição. |
| Workable | `workable` | Consulta quadros públicos sem chave. |
| Breezy HR | `breezy` | Consulta o JSON público e a página oficial da vaga para obter a descrição. |
| Discovery ATS | `ats_discovery` | Busca páginas públicas de InHire, Sólides, Lever, Ashby e Greenhouse; requer Serper e Gemini. |
| Jooble | `jooble` | Requer `JOOBLE_API_KEY`. |
| SerpApi | `serpapi` | Requer `SERPAPI_API_KEY`. |
| LoopCV | `loopcv` | Requer `LOOPCV_API_KEY` e `LOOPCV_LOOP_ID`. |
| TheirStack | `theirstack` | Requer `THEIRSTACK_API_KEY`. |
| GitHub (backend-br e frontendbr) | `github_vagas` | Issues abertas dos dois repositórios, sem chave. `GITHUB_TOKEN` é opcional. |
| Jobicy | `jobicy` | API sem chave; vagas remotas abertas ao Brasil. |
| Remote OK | `remoteok` | API sem chave; só as vagas que aceitam o Brasil. |
| Himalayas | `himalayas` | API sem chave; as 100 vagas mais recentes abertas ao Brasil. |
| We Work Remotely | `weworkremotely` | Só o RSS público. |
| Quickin | `quickin` | API pública das páginas de carreiras; vagas no Nordeste ou remotas das empresas de `QUICKIN_COMPANIES`. |

O pipeline pode limitar resultados por página ou por fonte, conforme a implementação de cada adaptador. A presença de um cliente de API no código, por si só, não significa que a fonte esteja ativa: a lista de execução está em `main.py`.

## Etapas

1. Cada adaptador descobre vagas e as converte em registros brutos.
2. O normalizador limpa e padroniza os campos, incluindo descrições, modalidade, senioridade, tipo de contratação e datas.
3. O validador rejeita registros que não atendem às regras de integridade.
4. Os payloads brutos aceitos e as vagas normalizadas são mesclados nos arquivos JSON.
5. As vagas válidas são sincronizadas com a tabela `jobs` do MySQL.
6. As vagas salvas passam pela [verificação](#verificação-periódica-das-vagas), com as mesmas regras do comando separado.

Falhas de rede e outros erros transitórios não são, por si sós, considerados prova de que uma vaga expirou.

## Verificação periódica das vagas

Comando separado que só verifica as vagas salvas, sem coletar e sem chamar a API da Adzuna. Execute a partir de `scraper-dashboard/python-scraper`:

```powershell
python -m scraper.verification.verify_jobs --simular   # mostra o que sairia
python -m scraper.verification.verify_jobs             # remove
```

- Fontes que não são a Adzuna: a vaga só sai com HTTP 404, 410 ou aviso de vaga encerrada. Erro de rede, bloqueio e página ambígua mantêm a vaga.
- Adzuna: nenhum link é aberto; saem as vagas com mais de 45 dias.
- Jobicy, Himalayas, Remote OK, We Work Remotely e Quickin: nenhum link é aberto; a vaga sai quando a coleta passa 3 ou 7 dias sem reencontrá-la (`FEED_SOURCE_MAX_STALE_DAYS`). O prazo conta da última coleta da fonte, então uma API fora do ar não apaga nada. No Quickin ele conta por empresa: se só uma falhar, as vagas dela ficam até 10 dias (`SILENT_COMPANY_MAX_DAYS`).
- Trava: se houver pelo menos 5 vagas fora do ar e elas passarem de 20% das testadas, nenhuma é removida pelo link e o comando termina com erro. A Adzuna continua saindo por idade.
- Para remover mesmo assim, confira a simulação e rode com `--ignorar-trava`.

O `main.py` aplica as mesmas regras ao fim da coleta, sem opção de ignorar a trava.

O workflow `.github/workflows/verify-jobs.yml` roda isso uma vez por dia e tem execução manual, com opções de simular e de ignorar a trava. O GitHub só agenda e mostra o botão depois que o arquivo está na branch padrão (`main`).

## Painel de controle (Fase 3)

API FastAPI com uma tela em `/admin` para ligar e desligar fontes, pedir execuções, ver erros e revisar a quarentena. Roda **somente em 127.0.0.1** e exige um token de admin.

1. Aplique `migrations/002_fase3_painel.sql` no banco (manualmente; nada é criado sozinho). Sem essas tabelas, o `main.py` e o GitHub Actions continuam rodando todas as fontes.
2. Gere um token e coloque no `.env` (mínimo de 24 caracteres; o painel não sobe sem ele):

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   ```dotenv
   ADMIN_TOKEN=cole_o_token_aqui
   ```

3. Em dois terminais, a partir desta pasta:

   ```powershell
   python -m scraper.panel          # API e tela: http://127.0.0.1:8765/admin
   python -m scraper.panel.worker   # executa a fila (só um worker por banco)
   ```

   Os dois mostram ao iniciar o host e o nome do banco (nunca a senha). A porta pode ser trocada com `PANEL_PORT`; o endereço é fixo.

Rotas (todas com `Authorization: Bearer <token>`, exceto `/health` e a página `/admin`):

| Rota | O que faz |
| --- | --- |
| `GET /sources`, `PATCH /sources/{id}` | Lista as fontes; liga ou desliga (`{"enabled": false}`). O `main.py` pula as desligadas. |
| `POST /sources/{id}/run` | Grava o pedido na fila e responde `202` com `run_id`. `409` se a fonte estiver desligada, na fila ou rodando. |
| `GET /runs`, `GET /runs/{id}` | Execuções com início, fim, contagens e erro. |
| `POST /runs/{id}/retry` | Repete uma execução que falhou (`409` se não falhou ou se já há outra ativa). |
| `GET /jobs/staging` | Quarentena pendente, com o motivo da última tentativa de aprovação. |
| `POST /jobs/{id}/approve`, `POST /jobs/{id}/reject` | `{id}` é o id da quarentena. Aprovar entra na fila do worker; rejeitar resolve o item e bloqueia a URL. |
| `GET /metrics/summary` | Fontes, fila, execuções, quarentena, cache e vagas. |

A quarentena guarda só a URL e um trecho do texto, então **aprovar** pede ao worker que baixe a página de novo (só HTTPS dos domínios de `ALLOWED_DISCOVERY_DOMAINS`, conferidos também após cada redirecionamento), extraia com o Gemini, normalize e valide. A aprovação não passa pelo cache de URLs nem pelas assinaturas. Se falhar (Gemini recusou, rede, validação), o item continua pendente com o motivo na tela e **nada é marcado como `dead`**.

Testes do painel usam um MySQL local temporário (XAMPP em 127.0.0.1, banco `tmp_painel_*`, apagado ao final) e são pulados se ele não estiver disponível.

## Renderização com Playwright (Fase 4)

Algumas páginas de vaga só existem depois do JavaScript. Confirmado: uma vaga em
`jobs.ashbyhq.com` entrega ao httpx apenas "You need to enable JavaScript to run
this app." (89 caracteres), enquanto Lever e Greenhouse entregam a vaga completa.
Por isso o Playwright é só **reserva**: o fluxo continua httpx primeiro, e o
navegador entra apenas quando o domínio está em `RENDER_DOMAINS`
(`scraper/render/policy.py`, hoje só `ashbyhq.com`) e a página tem menos de 400
caracteres de texto (ou um aviso de "ative o JavaScript" numa página curta).
Vale para a descoberta de ATS (`ats_discovery`) e para a aprovação manual da
quarentena. Se o worker não estiver rodando, estiver bloqueado ou demorar, tudo
segue como antes.

Instalação (opcional; o `main.py`, o painel e o GitHub Actions não precisam):

```bash
pip install -r requirements-render.txt
python -m playwright install chromium
```

Aplique **uma vez** `migrations/003_fase4_render.sql` no banco do portal (tabela
`render_requests`) e suba o worker, que é um processo separado:

```bash
python -m scraper.render.worker            # fica esperando pedidos
python -m scraper.render.worker --once     # esvazia a fila e sai
```

| Limite | Variável | Padrão | Máximo |
|---|---|---|---|
| Páginas ao mesmo tempo | `RENDER_MAX_CONCURRENT` | 2 | 4 |
| Tempo por página | `RENDER_PAGE_TIMEOUT_S` | 20 s | 60 s |
| Páginas por execução do worker | `RENDER_MAX_PAGES` | 50 | 500 |
| Espera de quem pediu o resultado | `RENDER_WAIT_S` | 60 s | 300 s |

Só um worker por banco (trava `GET_LOCK` do MySQL); ao iniciar ele mostra o host
e o nome do banco, nunca a senha.

Regras que o navegador segue:

- Só HTTPS em `ALLOWED_DISCOVERY_DOMAINS`. O Chromium não consulta o filtro no
  destino de um redirecionamento, então o documento principal é buscado com
  `max_redirects=0` e cada redirecionamento é conferido **antes** de abrir o
  destino. Iframes, imagens, fontes e mídia são bloqueados, e subrequisições
  nunca vão para HTTP, localhost ou rede privada.
- Login, CAPTCHA, desafio anti-bot e HTTP 401/403/429 viram `blocked`: nada é
  resolvido, contornado nem repetido. Sem stealth, proxy, cookies guardados ou
  User-Agent falso; um contexto novo por página.

Testes: `tests/test_render_*.py` usam o Chromium local com páginas de fixture (sem
rede) e o MySQL temporário do `conftest.py`. O teste contra o Ashby real fica
desligado: `RUN_LIVE_RENDER=1 pytest tests/test_render_browser.py`.

## Fila, retry, deduplicação e score de qualidade (Fase 2)

Migration manual `migrations/004_fase2_retry_qualidade.sql` (aplicar uma vez no
banco real; sem ela tudo continua funcionando, só sem retry automático e sem a
faixa de revisão por score).

- **Retry automático**: falha transitória (rede, timeout, HTTP 408/429, 5xx, banco
  fora) agenda nova execução em 5 min, depois 30 min, depois 2 h (no máximo 3).
  Erro permanente (chave inválida, HTTP 4xx, dado inválido) não repete. Uma fonte
  cuja rede falhou aparece como **falha**, não como "sucesso com 0 vagas"; o que
  foi coletado antes da falha fica gravado. Rodar a fonte à mão substitui a
  tentativa agendada.
- **Deduplicação no MySQL**: ID externo, URL canônica, hash de conteúdo e
  similaridade. Vaga alterada é **atualizada**, igual só renova `fetched_at`,
  repetida é descartada. Ver `docs/adr/0006-deduplicacao-em-quatro-niveis.md`.
- **Score de qualidade** (`scraper/quality.py`): 75 ou mais publica; 50 a 74 vai
  para a quarentena com motivo `quality_review` (aprovar/rejeitar no painel);
  abaixo de 50 rejeita.
- `python -m scraper.sources.ats_discovery --limit 5` testa a descoberta sozinha,
  sem gravar nada (usa as chaves reais, então gasta cota).

## Descoberta e memória de erros (steps2, etapas 19 a 26)

O adaptador `ats_discovery` alterna diariamente entre dorks públicos do Serper para InHire, Sólides, Lever, Ashby e Greenhouse. Ele filtra URLs já persistidas no cache ou na tabela `jobs`, valida os hosts permitidos e baixa a página com o mesmo User-Agent e circuit breaker do cliente HTTP.

O HTML é limpo e limitado a 12.000 caracteres antes de ser enviado ao `gemini-2.5-flash-lite` com saída estruturada. A vaga extraída passa pelo normalizador e validador existentes. Páginas ambíguas vão para `quarantine_jobs`; o worker independente `python -m scraper.enrichment.signature_learner` classifica a quarentena e grava assinaturas somente em *shadow mode* (`approved = 0`). Nenhuma assinatura gerada é ativada automaticamente.

Execute o worker localmente a partir de `scraper-dashboard/python-scraper`:

```powershell
python -m scraper.enrichment.signature_learner
```

No GitHub Actions, configure `GEMINI_API_KEY` e `SERPER_API_KEY` como Repository Secrets. A execução principal roda o scraper primeiro; o worker de assinaturas é uma etapa separada depois dele.

Para revisar regras após alguns dias, inspecione `blocked_signatures` e só aprove regras precisas manualmente:

```sql
SELECT id, domain, pattern_type, pattern_value, confidence
FROM blocked_signatures
WHERE approved = 0
ORDER BY confidence DESC, created_at DESC;

UPDATE blocked_signatures
SET approved = 1
WHERE id = <id_revisado>;
```

## Instalação e execução

Na pasta `scraper-dashboard`, crie e ative um ambiente virtual, instale os requisitos e execute o ponto de entrada:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r .\python-scraper\requirements.txt
python .\python-scraper\main.py
```

Configure as variáveis de ambiente no arquivo local `scraper-dashboard/.env`. Os nomes necessários são:

```dotenv
DB_HOST=localhost
DB_PORT=3306
DB_NAME=nome_do_banco
DB_USER=usuario
DB_PASSWORD=sua_senha
DB_USE_SSL=false
ADZUNA_APP_ID=seu_app_id
ADZUNA_APP_KEY=sua_app_key
GEMINI_API_KEY=sua_chave_gemini
SERPER_API_KEY=sua_chave_serper
ADMIN_TOKEN=token_do_painel_com_24_ou_mais_caracteres
```

Use credenciais próprias e mantenha `.env`/`.env.local` fora do controle de versão (o `.gitignore` já os ignora). As variáveis `DB_*` configuram a conexão MySQL; `DB_USE_SSL` habilita SSL no scraper quando definido como `true`. As variáveis `ADZUNA_*` são necessárias para a Adzuna. `GEMINI_API_KEY` e `SERPER_API_KEY` habilitam a descoberta e extração da Fase 2; sem elas, as fontes da Fase 1 continuam executando.

Jobicy, Himalayas, Remote OK e We Work Remotely exigem que o site cite a fonte com link em cada vaga; as condições estão em [`docs/allowlist-fontes.md`](docs/allowlist-fontes.md).

Os slugs de empresas dos ATS públicos ficam em `scraper/config.py`. Edite as listas `ATS_COMPANIES` para ajustar os quadros monitorados. Respostas 404 são registradas como aviso e ignoradas. O scraper envia o User-Agent `VagasNordestinasBot/1.0 (+https://vagasnordestinas.com)` e aguarda 0,5 segundo entre consultas a empresas.

## Arquivos gerados

- `data/raw/jobs.json`: payloads originais das vagas aprovadas na validação, identificados pela fonte e pelo ID externo (ou por hash quando não há ID).
- `data/processed/jobs.json`: vagas validadas e normalizadas.

As gravações JSON são incrementais e atômicas para reduzir o risco de corromper os arquivos. Esses arquivos são armazenados sob `python-scraper/data/`.

## Testes

Execute a suíte a partir da pasta `scraper-dashboard`:

```powershell
python -m pytest .\python-scraper\tests
```

## Estrutura

```text
python-scraper/
├── data/
│   ├── raw/          # Payloads originais das APIs
│   └── processed/    # Vagas validadas e normalizadas em JSON
├── scraper/
│   ├── deduplication/# Algoritmos de deduplicação e fusão (merge)
│   ├── fetching/     # Clientes HTTP resilientes (httpx)
│   ├── models/       # Modelos de dados Pydantic (RawJob e NormalizedJob)
│   ├── render/       # Playwright como reserva (Fase 4) e worker de renderização
│   ├── normalization/# Limpeza de HTML, parsing de datas e enums
│   ├── sources/      # Adaptadores específicos de cada fonte (JobSourceAdapter)
│   ├── storage/      # Persistência segura em UTF-8 com escrita atômica
│   └── validation/   # Regras de integridade de vagas
├── tests/            # Suíte de testes unitários com pytest
├── main.py           # Pipeline principal de execução
├── pytest.ini
└── requirements.txt
```

## APIs opcionais

Configure as chaves no `.env` do projeto para habilitar Jooble (`JOOBLE_API_KEY`), SerpApi (`SERPAPI_API_KEY`), LoopCV (`LOOPCV_API_KEY` e `LOOPCV_LOOP_ID`) e TheirStack (`THEIRSTACK_API_KEY`). O LoopCV usa um loop já criado na conta e não cria buscas recorrentes automaticamente. A consulta TheirStack retorna até 5 vagas por execução por padrão; cada vaga retornada consome 1 crédito.

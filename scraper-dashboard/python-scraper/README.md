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
| Jooble | `jooble` | Requer `JOOBLE_API_KEY`. |
| SerpApi | `serpapi` | Requer `SERPAPI_API_KEY`. |
| LoopCV | `loopcv` | Requer `LOOPCV_API_KEY` e `LOOPCV_LOOP_ID`. |
| TheirStack | `theirstack` | Requer `THEIRSTACK_API_KEY`. |

O pipeline pode limitar resultados por página ou por fonte, conforme a implementação de cada adaptador. A presença de um cliente de API no código, por si só, não significa que a fonte esteja ativa: a lista de execução está em `main.py`.

## Etapas

1. Cada adaptador descobre vagas e as converte em registros brutos.
2. O normalizador limpa e padroniza os campos, incluindo descrições, modalidade, senioridade, tipo de contratação e datas.
3. O validador rejeita registros que não atendem às regras de integridade.
4. Os payloads brutos aceitos e as vagas normalizadas são mesclados nos arquivos JSON.
5. As vagas válidas são sincronizadas com a tabela `jobs` do MySQL.
6. Vagas armazenadas e links de candidatura são revalidados; só registros comprovadamente inválidos são removidos.

Falhas de rede e outros erros transitórios não são, por si sós, considerados prova de que uma vaga expirou.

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
```

Use credenciais próprias e mantenha o arquivo `.env` fora do controle de versão. As variáveis `DB_*` configuram a conexão MySQL; `DB_USE_SSL` habilita SSL no scraper quando definido como `true`. As duas variáveis `ADZUNA_*` são necessárias para a Adzuna.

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

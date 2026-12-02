# Scraper Python

English documentation: [`README.en.md`](./README.en.md).

Pipeline que coleta vagas de tecnologia, converte os dados das fontes para um formato comum, valida os registros e os salva em JSON e MySQL.

## Fontes ativas

O `main.py` executa estes adaptadores:

| Fonte | Identificador | Observações |
| --- | --- | --- |
| Adzuna | `adzuna` | Busca vagas no Brasil; requer `ADZUNA_APP_ID` e `ADZUNA_APP_KEY`. |
| Remotive | `remotive` | Busca vagas da categoria de desenvolvimento de software. |
| Arbeitnow | `arbeitnow` | Consulta a API pública de vagas. |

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

## Arquivos gerados

- `data/raw/jobs.json`: payloads originais das vagas aprovadas na validação, identificados pela fonte e pelo ID externo (ou por hash quando não há ID).
- `data/processed/jobs.json`: vagas validadas e normalizadas.

As gravações JSON são incrementais e atômicas para reduzir o risco de corromper os arquivos. Esses arquivos são armazenados sob `python-scraper/data/`.

## Testes

Execute a suíte a partir da pasta `scraper-dashboard`:

```powershell
python -m pytest .\python-scraper\tests
```

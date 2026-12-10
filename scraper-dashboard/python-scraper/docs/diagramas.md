# Diagramas

## Fluxo de coleta

```mermaid
flowchart LR
    GH[GitHub Actions<br/>main.py] --> P
    W[Worker do painel<br/>scraper_runs] --> P
    P[pipeline.process_source] --> A[Adaptadores<br/>14 fontes]
    A -->|discover / fetch / parse| N[normalize_job]
    N --> V[validate_job<br/>allowlist de domínios]
    V -->|válida| J[(MySQL jobs)]
    V -->|ambígua| Q[(quarantine_jobs)]
    V -->|morta| C[(scraper_url_cache)]
    J --> S[Site lê jobs]
    VJ[verify_jobs<br/>1x por dia] -->|remove vagas encerradas| J
```

## Modelo de dados

```mermaid
erDiagram
    jobs ||--o{ job_embeddings : "job_id"
    jobs ||--o{ match_runs : "job_id"
    scraper_sources ||--o{ scraper_runs : "source"
    quarantine_jobs ||--o{ scraper_runs : "target_id (approve)"
    scraper_url_cache {
        char url_hash PK
        varchar status
        datetime retry_after
    }
    jobs {
        int id PK
        varchar source
        varchar external_id
        text source_url
        varchar content_hash UK
        datetime fetched_at
    }
    scraper_runs {
        bigint id PK
        varchar kind
        varchar status
        bigint retry_of
    }
    render_requests {
        bigint id PK
        varchar status
        mediumtext html
    }
```

## Painel, worker e renderização

```mermaid
sequenceDiagram
    participant U as Admin (navegador)
    participant API as Painel FastAPI (127.0.0.1)
    participant DB as MySQL
    participant W as Worker do painel
    participant R as Worker de renderização
    U->>API: POST /sources/{id}/run (token)
    API->>DB: INSERT scraper_runs (queued)
    API-->>U: 202 run_id
    W->>DB: claim (GET_LOCK) e executa a fonte
    W->>DB: SELECT render_requests (httpx não bastou)
    R->>DB: claim, abre página com Playwright
    R->>DB: grava html ou blocked
    W->>DB: grava vagas e finaliza a execução
    U->>API: GET /runs/{id}
```

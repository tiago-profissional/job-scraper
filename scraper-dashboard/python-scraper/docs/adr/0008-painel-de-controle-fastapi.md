# ADR 0008: painel de controle em FastAPI

Status: Implementado

## Decisão
O painel (`scraper/panel/`) é uma API FastAPI mais uma tela estática em `/admin`,
presa a `127.0.0.1`, com token de admin (`ADMIN_TOKEN`, 24+ caracteres) e sem
segredos na tela, nos logs ou no git. Ele só **enfileira** execuções em
`scraper_runs` e responde 202; um worker separado executa. `POST /sources/{id}/run`
responde 409 se a fonte estiver desligada, na fila ou rodando. A aprovação da
quarentena baixa a página de novo (HTTPS, domínios permitidos) e, se falhar,
deixa o item pendente com o motivo.

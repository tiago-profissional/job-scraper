# ADR 0002: arquitetura em Python mantida; NestJS e Next.js não adotados

Status: Implementado

## Contexto
Surgiu a pergunta se o backend do scraper e da API deveria migrar para NestJS ou
Next.js. O scraper, o painel de controle e o backend do site já são Python
(FastAPI), e a equipe trabalha nessa stack.

## Decisão
A arquitetura atual em Python foi mantida. **NestJS e Next.js não foram
adotados** para o scraper, para o painel nem para o backend. Nenhuma linguagem,
framework ou serviço novo foi adicionado nas fases 0 a 5.

O portal em Next.js que já existia em `next-app/nextjs-app` (e a cópia em
`scraper-dashboard/`) não foi alterado por estas fases; esta decisão trata de
não ampliar essa stack, não de removê-la.

## Consequências
- Um único conjunto de dependências Python (`requirements.txt`; Playwright fica
  à parte, em `requirements-render.txt`).
- Código compartilhado entre scraper, painel, worker e backend (ex.: pipeline,
  verificação de vagas).

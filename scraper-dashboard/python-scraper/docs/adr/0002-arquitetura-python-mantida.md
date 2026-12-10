# ADR 0002: arquitetura em Python mantida; NestJS e Next.js não adotados

Status: Implementado

## Contexto
Surgiu a pergunta se o backend do scraper e da API deveria migrar para NestJS ou
Next.js. O scraper, o painel de controle e o backend do site já são Python
(FastAPI), e a equipe trabalha nessa stack.

## Decisão
A arquitetura atual em Python foi mantida. **NestJS e Next.js não foram
adotados** para o scraper, para o painel nem para o backend. Nenhuma linguagem,
framework ou serviço novo foi adicionado nas fases 0 a 5 (a alteração no portal
usou só o Next.js, o TypeScript e o MySQL que ele já tinha).

O portal em Next.js que já existia em `next-app/nextjs-app` **foi alterado na
Fase 5**, só para esconder vagas expiradas: a regra de vaga ativa (vista nos
últimos 45 dias em UTC e URL http/https) está em `app/lib/job-active.ts` e vale
na listagem, contagem, filtros, busca por ID, compartilhamento, recomendações e
comparação com o currículo (ver ADR 0010). Isso foi feito dentro da stack que
já existia: nenhuma tecnologia, framework ou serviço novo entrou no portal. A
cópia em `scraper-dashboard/` não foi alterada. Esta decisão continua tratando
de não ampliar essa stack, não de removê-la.

## Consequências
- Um único conjunto de dependências Python (`requirements.txt`; Playwright fica
  à parte, em `requirements-render.txt`).
- Código compartilhado entre scraper, painel, worker e backend (ex.: pipeline,
  verificação de vagas).

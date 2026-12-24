# Allowlist de fontes e domínios

Só as fontes abaixo rodam. Os domínios dizem onde o link de uma vaga pode estar
(`ALLOWED_DOMAINS`, em `scraper/validation/job_validator.py`). Um teste
(`tests/test_docs.py`) confere esta tabela com o código e com a migration 002.

| Fonte (slug) | Tipo | Domínios permitidos |
|---|---|---|
| adzuna | API | adzuna.com.br |
| remotive | API | remotive.com |
| arbeitnow | API | arbeitnow.com, github.com |
| greenhouse | quadros de empresas | greenhouse.io |
| ashby | quadros de empresas | ashbyhq.com |
| lever | quadros de empresas | lever.co |
| smartrecruiters | quadros de empresas | smartrecruiters.com |
| workable | quadros de empresas | workable.com |
| breezy | quadros de empresas | breezy.hr |
| ats_discovery | busca (Serper) + IA (Gemini) | inhire.app, solides.jobs, lever.co, ashbyhq.com, greenhouse.io |
| jooble | agregador | qualquer (`*`) |
| serpapi | agregador | qualquer (`*`) |
| loopcv | agregador | qualquer (`*`) |
| theirstack | agregador | qualquer (`*`) |
| github_vagas | issues do GitHub | github.com |
| jobicy | API | jobicy.com |
| remoteok | API | remoteok.com |
| himalayas | API | himalayas.app |
| weworkremotely | RSS | weworkremotely.com |
| quickin | quadros de empresas | quickin.io |

## Condições de uso das fontes novas (conferidas em 24/12/2026)
| Fonte | O que os termos pedem |
|---|---|
| jobicy | Permite agregadores. Crédito visível à Jobicy e candidatura pelo link dela; não distribuir as vagas a plataformas externas (Google Jobs, Jooble, LinkedIn). |
| himalayas | Só em sites próprios. Crédito visível com link e `applicationLink` sem alteração; não repassar a outros sites nem gerar `JobPosting`. |
| remoteok | Citar o Remote OK e linkar a página dele sem `nofollow`; não usar o logotipo. |
| weworkremotely | A página do RSS libera o uso com atribuição. Os termos da **API** (não usada) proíbem concorrer com eles e guardar dados; eles não dizem se valem para o RSS. |
| quickin | API pública da página de carreiras, sem token. Os termos tratam só do cliente contratante. Candidatura pela página do Quickin. |
| github_vagas | Issues públicas de `backend-br/vagas` e `frontendbr/vagas`. |

As páginas de jobicy, himalayas, remoteok, weworkremotely e quickin nunca são
abertas pelo scraper: a vaga sai quando a coleta deixa de reencontrá-la
(`FEED_SOURCE_MAX_STALE_DAYS`, em `scraper/fetching/job_scope.py`). No Quickin o
prazo conta por empresa; a que não traz nenhuma vaga por 10 dias perde as antigas
(`SILENT_COMPANY_MAX_DAYS`).

Fora da lista: **Working Nomads** (os termos proíbem usar o serviço para criar
produto concorrente), **Gupy** e **Sólides** (dependem de autorização).

## Domínios de descoberta e de aprovação por IA
`ALLOWED_DISCOVERY_DOMAINS` (`scraper/sources/ats_discovery.py`): inhire.app,
solides.jobs, lever.co, ashbyhq.com, greenhouse.io. Só HTTPS, conferido antes
de cada requisição e depois de cada redirecionamento.

## Domínios que podem usar o navegador
`RENDER_DOMAINS` (`scraper/render/policy.py`): ashbyhq.com. Precisa estar
também na lista de descoberta.

## Empresas dos quadros (`scraper/config.py`, `ATS_COMPANIES`)
greenhouse: quintoandar, wildlifestudios, brex, remote, gitlab, stone, inter,
xpinc, agibank, c6bank, arcoeducacao, sumup, getnet, jusbrasil.
lever: loadsmart, ciandt.
ashby: linear, notion, ramp, replit, supabase. workable: hotjar, aircall, n26.
smartrecruiters: deliveryhero, redbull, sodexo. breezy: databricks,
digitalocean, hackerone.

Nos quadros de `NORTHEAST_ONLY_BOARDS` (stone, inter, xpinc, agibank, c6bank,
arcoeducacao, sumup, getnet, jusbrasil e ciandt) só entram vagas no Nordeste ou
remotas no Brasil, sem "banco de talentos". A coleta não abre a página dessas
vagas, porque elas acabaram de vir da API da empresa; a verificação diária abre.

## Empresas do Quickin (`scraper/config.py`, `QUICKIN_COMPANIES`)
Só entram vagas no Nordeste ou remotas: vitaedesenvolvimento, gamestation,
telesilengenharia, alyconsultoria, sacavalcante, globalconsultoria, grupovelas,
reponto, grupog4r, holiste, fpdhconsultoria, humtech, mirasol, ci, alifenino, ws,
rcstecnologia, rhgrandestalentos, infox, dealerhunter, sinqia, botcity,
rodriguesassessoria, grupowish, vanessabrilhante, 360bpo, arttha, meutudo,
vivaartefotografia, mollicait, imaginebeyond, reply, indt, seekerh, recrutify,
distrito.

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

## Domínios de descoberta e de aprovação por IA
`ALLOWED_DISCOVERY_DOMAINS` (`scraper/sources/ats_discovery.py`): inhire.app,
solides.jobs, lever.co, ashbyhq.com, greenhouse.io. Só HTTPS, conferido antes
de cada requisição e depois de cada redirecionamento.

## Domínios que podem usar o navegador
`RENDER_DOMAINS` (`scraper/render/policy.py`): ashbyhq.com. Precisa estar
também na lista de descoberta.

## Empresas dos quadros (`scraper/config.py`, `ATS_COMPANIES`)
greenhouse: nubank, quintoandar, wildlifestudios, brex, remote, gitlab, deel,
automattic. lever: creditas, loggi, vtex, loadsmart, gympass, wellhub.
ashby: linear, notion, ramp, replit, supabase. workable: hotjar, aircall, n26.
smartrecruiters: deliveryhero, redbull, sodexo. breezy: databricks,
digitalocean, hackerone.

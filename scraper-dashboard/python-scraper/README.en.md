# Python Scraper

A pipeline that collects technology job listings, converts source data to a common format, validates records, and stores them in JSON and MySQL.

## Active sources

`main.py` runs these adapters:

| Source | Identifier | Notes |
| --- | --- | --- |
| Adzuna | `adzuna` | Searches for jobs in Brazil; requires `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`. |
| Remotive | `remotive` | Searches the software development category. |
| Arbeitnow | `arbeitnow` | Queries the public job API. |
| Greenhouse | `greenhouse` | Queries public job boards. |
| Ashby | `ashby` | Queries public job boards. |
| Lever | `lever` | Queries public job boards without an API key. |
| SmartRecruiters | `smartrecruiters` | Queries public postings and fetches official job details. |
| Workable | `workable` | Queries public job boards without an API key. |
| Breezy HR | `breezy` | Reads the public JSON board and official job pages for descriptions. |
| ATS discovery | `ats_discovery` | Searches public InHire, Sólides, Lever, Ashby, and Greenhouse pages; requires Serper and Gemini. |
| Jooble | `jooble` | Requires `JOOBLE_API_KEY`. |
| SerpApi | `serpapi` | Requires `SERPAPI_API_KEY`. |
| LoopCV | `loopcv` | Requires `LOOPCV_API_KEY` and `LOOPCV_LOOP_ID`. |
| TheirStack | `theirstack` | Requires `THEIRSTACK_API_KEY`. |
| GitHub (backend-br and frontendbr) | `github_vagas` | Open issues from both repositories, no key needed. `GITHUB_TOKEN` is optional. |
| Jobicy | `jobicy` | API without a key; remote jobs open to Brazil. |
| Remote OK | `remoteok` | API without a key; only jobs that accept Brazil. |
| Himalayas | `himalayas` | API without a key; the 100 most recent jobs open to Brazil. |
| We Work Remotely | `weworkremotely` | Public RSS feed only. |
| Quickin | `quickin` | Public careers-page API; Northeast or remote jobs from the companies in `QUICKIN_COMPANIES`. |

Jobicy, Himalayas, Remote OK, and We Work Remotely require the site to credit the source with a link on every job; the conditions are in [`docs/allowlist-fontes.md`](docs/allowlist-fontes.md) (Portuguese).

The pipeline may limit results per page or source, depending on each adapter's implementation. Having an API client in the code does not necessarily mean that source is active: the execution list is in `main.py`.

## Pipeline stages

1. Each adapter discovers listings and converts them into raw records.
2. The normalizer cleans and standardizes fields, including descriptions, work modes, seniority, employment types, and dates.
3. The validator rejects records that do not meet the data integrity rules.
4. Accepted raw payloads and normalized listings are merged into JSON files.
5. Valid listings are synchronized with the MySQL `jobs` table.
6. Stored listings are verified. Adzuna jobs are removed after 45 days. Jobicy, Himalayas, Remote OK, We Work Remotely, and Quickin links are never opened: a job is removed when collection has not seen it for 3 or 7 days, counted from the source's last successful collection (`FEED_SOURCE_MAX_STALE_DAYS`). For Quickin the period is counted per company, and a company that returns no jobs keeps its old ones for up to 10 days (`SILENT_COMPANY_MAX_DAYS`). All other jobs are removed only on HTTP 404, 410 or a closed-job notice. See the Portuguese README for the safety limit and the standalone command.

Network failures and other transient errors are not, by themselves, considered proof that a listing has expired.

## Install and run

From the `scraper-dashboard` directory, create and activate a virtual environment, install dependencies, and run the entry point:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r .\python-scraper\requirements.txt
python .\python-scraper\main.py
```

Configure environment variables in the local `scraper-dashboard/.env` file:

```dotenv
DB_HOST=localhost
DB_PORT=3306
DB_NAME=your_database
DB_USER=your_user
DB_PASSWORD=your_password
DB_USE_SSL=false
ADZUNA_APP_ID=your_app_id
ADZUNA_APP_KEY=your_app_key
GEMINI_API_KEY=your_gemini_key
SERPER_API_KEY=your_serper_key
```

Use your own credentials and keep `.env` and `.env.local` out of version control; the `.gitignore` already excludes them. `DB_*` variables configure the MySQL connection; setting `DB_USE_SSL` to `true` enables SSL for the scraper. Both `ADZUNA_*` variables are required for Adzuna. `GEMINI_API_KEY` and `SERPER_API_KEY` enable Phase 2 discovery; without them, Phase 1 sources continue to run.

Public ATS company slugs are configured in `scraper/config.py` (`ATS_COMPANIES`). Update those lists to change the boards checked. 404 responses are logged as warnings and skipped. Requests use the `VagasNordestinasBot/1.0 (+https://vagasnordestinas.com)` User-Agent and wait 0.5 seconds between company boards.

## Phase 2: discovery and error memory

The `ats_discovery` adapter rotates daily through public Serper queries for InHire, Sólides, Lever, Ashby, and Greenhouse. It filters URLs already in the cache or `jobs`, restricts supported ATS hosts, and fetches pages with the shared User-Agent and circuit breaker.

HTML is cleaned and capped at 12,000 characters before structured extraction with `gemini-2.5-flash-lite`. Extracted jobs go through the existing normalizer and validator. Ambiguous pages enter `quarantine_jobs`; the separate `python -m scraper.enrichment.signature_learner` worker stores learned rules in shadow mode (`approved = 0`). Learned rules are never automatically activated.

Configure `GEMINI_API_KEY` and `SERPER_API_KEY` as GitHub Actions Repository Secrets. The workflow runs the scraper first, followed by the separate signature-learning worker.

## Generated files

- `data/raw/jobs.json`: original payloads for listings that passed validation, identified by source and external ID (or by a hash when no ID is available).
- `data/processed/jobs.json`: validated and normalized listings.

JSON writes are incremental and atomic to reduce the risk of file corruption. These files are stored under `python-scraper/data/`.

## Tests

Run the test suite from the `scraper-dashboard` directory:

```powershell
python -m pytest .\python-scraper\tests
```

See the [English project guide](../README.en.md) or the [Portuguese scraper guide](./README.md).

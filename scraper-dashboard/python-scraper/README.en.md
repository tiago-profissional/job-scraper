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

The pipeline may limit results per page or source, depending on each adapter's implementation. Having an API client in the code does not necessarily mean that source is active: the execution list is in `main.py`.

## Pipeline stages

1. Each adapter discovers listings and converts them into raw records.
2. The normalizer cleans and standardizes fields, including descriptions, work modes, seniority, employment types, and dates.
3. The validator rejects records that do not meet the data integrity rules.
4. Accepted raw payloads and normalized listings are merged into JSON files.
5. Valid listings are synchronized with the MySQL `jobs` table.
6. Stored listings and application links are revalidated; only records confirmed to be invalid are removed.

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
```

Use your own credentials and keep `.env` out of version control. `DB_*` variables configure the MySQL connection; setting `DB_USE_SSL` to `true` enables SSL for the scraper. Both `ADZUNA_*` variables are required for Adzuna.

Public ATS company slugs are configured in `scraper/config.py` (`ATS_COMPANIES`). Update those lists to change the boards checked. 404 responses are logged as warnings and skipped. Requests use the `VagasNordestinasBot/1.0 (+https://vagasnordestinas.com)` User-Agent and wait 0.5 seconds between company boards.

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

# JobMatch Agent

A job discovery workspace for students and early-career candidates. It collects listings from the public Remotive and Arbeitnow APIs, searches them with PostgreSQL full-text and pgvector retrieval, and includes a profile, saved jobs and a Groq-backed assistant.

Stack: FastAPI, SQLAlchemy, Alembic, PostgreSQL 16 + pgvector, FastEmbed (MiniLM, 384d), React/Vite, Docker Compose.

## Run with Docker

Copy `.env.example` to `.env`, set the secrets and `GROQ_API_KEY`, then:

```bash
docker compose up --build -d
docker compose down
```

Open `http://localhost:3000`. Migrations run before the API starts. The volume `jobmatch_agent_pgdata` survives `docker compose down`. The list stays empty until the worker's first ingestion run.

## Run without Docker

Python 3.11 and Node 22. SQLite is the default and is meant for development only.

```bash
python -m venv .venv
# Linux: source .venv/bin/activate    Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
npm --prefix frontend install
npm --prefix frontend run build
alembic -c backend/alembic.ini upgrade head
uvicorn backend.app.main:app --port 3000
```

Run `python -m worker.main` in a second terminal to ingest.

## Search

`GET /api/jobs` (or `POST /api/jobs/search`) takes `query`, `location`, `work_mode`, `experience_level`, `employment_type`, `company`, `source`, `date_posted`, `sort` (`relevance`, `latest`, `recommended`), `page` and `page_size`.

- Filters are applied in SQL to every result.
- One or two query words must all match. Longer queries need 60% of them. A semantically similar listing also counts if its cosine similarity is at least `SEARCH_MIN_SIMILARITY` and it contains enough of the query's words (rare words weigh more; common spellings such as ML and machine learning are equivalent), or if its similarity is at least `SEARCH_STRONG_SIMILARITY`.
- So a query whose words appear in no listing, including a misspelt one, returns only very close matches, and normally nothing.
- If nothing matches, the result is empty.
- `relevance` ranks the best 300 keyword and 300 semantic candidates. `latest` orders all matches by publication date, undated last.
- The displayed "signal" is a ranking score, not a probability.

The thresholds have not been calibrated against labelled data. To see scores and keep/drop decisions for your data:

```bash
docker compose exec api python -m evals.similarity_probe "python backend intern" "pastry chef"
```

## Assistant

Job lists, saves and skill comparisons in replies are written by the server from database rows, so the text and the cards name the same listings. Experience level and work mode stated in a message are enforced by the backend. Without a stated preference, students and recent graduates are not shown senior roles. Skill matching is keyword based and can miss or over-match.

## Ingestion

A run ends as `completed`, `partial`, `rejected`, `failed`, `rate_limited` or `replayed`. Each source has a stored request budget and at most one run at a time.

- **Raw responses** are stored (gzip, one copy per checksum) with run, page and URL. Bodies are removed after `INGESTION_RAW_RETENTION_DAYS` (30); checksums and metadata stay.
- **Recovery:** a run that stops on a network error, 429, 5xx or crash is continued from its stored pages if they are under 6 hours old. A resumed snapshot updates jobs but never counts absences.
- **Versions:** `job_versions` gets a row only when a job really changes. Invalid records go to `quarantined_records` with a reason.
- **Retiring listings:** only full, single-pass snapshots that are at least half the size of recent ones count an absence. A job needs 3 absences spread over 24 hours. If more than 10% of a source (and more than 5 jobs) qualify, they are only proposed. Nothing is deleted. Absence from a feed does not prove a job is closed.

```bash
docker compose exec worker python -m backend.app.ingestion.cli runs          # quality metrics
docker compose exec worker python -m backend.app.ingestion.cli batches       # proposals
docker compose exec worker python -m backend.app.ingestion.cli show 1        # random sample
docker compose exec worker python -m backend.app.ingestion.cli apply 1       # or: reject 1, revert 1
docker compose exec worker python -m backend.app.ingestion.cli quarantine 12
docker compose exec worker python -m backend.app.ingestion.cli replay 12     # dry run; add --apply
docker compose exec worker python -m backend.app.ingestion.cli probe lever:acme
```

Replay makes no requests, never retires a job and never overwrites data newer than the replayed run.

## Company job boards

Greenhouse, Lever and Ashby are off until boards are listed in `.env`, then restart `api` and `worker`:

```
LEVER_BOARDS=acme=Acme Labs,other
```

| Source | What its documentation says |
|---|---|
| [Lever](https://github.com/lever/postings-api) | published postings are public and may be scraped by third parties |
| [Greenhouse](https://docs.greenhouse.io/job-board.html) | GET needs no authentication; may be rate limited; nothing on third-party aggregation |
| [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) | public API for showing your own postings; nothing on third-party aggregation |

Silence is not permission: check an employer's own terms before enabling its board. Request limits here are our own conservative choice. Use `probe` to see how many India/Bengaluru and early-career roles a board has. Boards that appeared in a web search for India roles (not live-tested, not enabled): `greenhouse:nirmata`, `lever:weekdayworks`, `lever:stable-money1`, `lever:drivetrain`, `lever:kobie`, `ashby:ema`.

## Cleaning and normalization

New and changed listings are normalized during ingestion. Source values stay as received; results go to separate columns (`description_text`, `country`, `region`, `city`, `eligibility`, `skills`, `salary_min/max/currency/period`). Level, work mode and employment type are `unknown` when the listing gives no evidence.

Stored jobs change only when you run these (take a `pg_dump` backup first):

```bash
docker compose exec worker python -m backend.app.transform.cli quality           # stored vs current rules, per source
docker compose exec worker python -m backend.app.transform.cli audit             # why work mode, type and skill figures change
docker compose exec worker python -m backend.app.transform.cli reprocess         # dry run
docker compose exec worker python -m backend.app.transform.cli reprocess --apply # re-embeds jobs whose text changed
docker compose exec worker python -m backend.app.transform.cli dedup             # dry run; add --apply to mark
docker compose exec worker python -m backend.app.transform.cli restore           # undo reprocess
```

Reprocessing is not an observation: it leaves `last_seen_at`, `updated_at`, content hashes, versions and reconciliation alone. Changes are logged in `job_transforms`. Duplicates are only marked (`canonical_job_id`); nothing is hidden or deleted. After changing a rule, raise `TRANSFORM_VERSION` in `transform/pipeline.py`.

## Sessions and production

Session routes need a session from `POST /api/session`; it expires after `SESSION_TTL_HOURS` without use. With `ENVIRONMENT=production`, startup fails unless `SECRET_KEY` (32+ characters), `ADMIN_TOKEN` (24+), the database password (12+) and a specific `FRONTEND_ORIGIN` are set. `POSTGRES_PASSWORD` only applies when the volume is first created.

## API

Swagger is at `/docs`. Main routes: `/health`, `/ready`, `/api/session`, `/api/jobs`, `/api/jobs/facets`, `/api/jobs/{id}`, `/api/dashboard`, `/api/sources`, `/api/profile`, `/api/profile/resume`, `/api/saved-jobs`, `/api/agent/chat`, `/api/agent/history`, `/api/agent/conversations/{id}`, and `POST /api/admin/ingest` (`X-Admin-Token`, queues a run for the worker).

## Tests

```bash
docker compose -f docker-compose.test.yml run --rm tests   # PostgreSQL
pytest -q                                                  # SQLite; PostgreSQL-only tests skip
npm --prefix frontend test                                 # frontend helpers
```

`evals/retrieval_eval.py` holds Precision@K, Recall@K, MRR and NDCG@K functions. There is no labelled query set yet, so no retrieval quality figures are claimed.

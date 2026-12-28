# JobMatch Agent

JobMatch Agent is an AI-powered job discovery workspace for people who want more than keyword search. It combines source-backed job ingestion, a transparent relevance signal, a candidate profile, saved jobs, and a grounded conversational assistant.

## What is included

The repository contains a FastAPI service, a React/Vite client, SQLAlchemy models, Alembic migrations, real FastEmbed MiniLM vectors, PostgreSQL pgvector retrieval, PostgreSQL full-text search with RRF fusion, Remotive and Arbeitnow adapters, a persistent six-hour worker, Docker Compose for Postgres + pgvector, Groq OpenAI-compatible tool calling, retrieval evaluation helpers, and automated tests. The local SQLite path is for deterministic development; the assistant does not silently replace Groq with a mock or keyword-based response.

## Run locally without Docker

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
npm --prefix frontend install
npm --prefix frontend run build
alembic -c backend/alembic.ini upgrade head
uvicorn backend.app.main:app --host 0.0.0.0 --port 3000
```

Open `http://localhost:3000`. The first request creates an anonymous session. The local default uses `sqlite:///./jobmatch.db`; set `DATABASE_URL` to PostgreSQL for production-like operation.

## Docker / PostgreSQL

Create `.env` from `.env.example`, replace secrets, then run:

```bash
docker compose up --build -d
docker compose down
```

The Postgres volume is named `jobmatch_agent_pgdata` and is not deleted by `docker compose down`. The API and worker wait for the database health check. The first API command runs the Alembic migrations before serving. Set `GROQ_API_KEY` for live assistant tool calling.

## Ingestion behaviour

A run ends as `completed`, `partial`, `rejected`, `failed` or `rate_limited`. Only `completed` runs can deactivate listings, and only after a listing is missing from two of them in a row. A snapshot under half the active count is treated as `partial`; if a source really has shrunk, set `INGESTION_MIN_SNAPSHOT_RATIO=0` until one run completes, then restore it. Each source has a request budget stored in the database (Remotive: 4 a day, 31 seconds apart) and at most one run at a time. Jobs are committed before embedding; missing vectors are retried on the next run. Demo jobs are no longer seeded, so the list is empty until the worker's first run.

## Sessions and production configuration

Session routes require a session issued by `POST /api/session`. It expires after `SESSION_TTL_HOURS` without use.

With `ENVIRONMENT=production` startup fails unless `SECRET_KEY` (32+ characters), `ADMIN_TOKEN` (24+), the database password (12+) and a specific `FRONTEND_ORIGIN` are set. `POSTGRES_PASSWORD` only applies when the database volume is first created; change an existing one with `ALTER USER` first. Use letters and digits, because it is placed in a URL.

## API surface

`GET /health` and `GET /ready` expose health; `POST /api/session` creates an anonymous session; `GET /api/jobs` and `POST /api/jobs/search` run backend-powered search; `GET/PUT /api/profile` manages the candidate; `POST /api/profile/resume` extracts a reviewable first pass; `GET /api/saved-jobs` and `POST/DELETE /api/saved-jobs/{job_id}` manage saved roles; `POST /api/agent/chat` and `GET/DELETE /api/agent/history` manage grounded conversations; `POST /api/admin/ingest` with `X-Admin-Token` queues source ingestion (HTTP 202); the worker (`python -m worker.main`) executes it. FastAPI Swagger is available at `/docs`.

## Configuration

See `.env.example` for `DATABASE_URL`, `SECRET_KEY`, `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_BASE_URL`, FastEmbed model/cache settings, `ADMIN_TOKEN`, and worker/retry settings. No credentials are hardcoded into the client. Groq is required for `/api/agent/chat`; without it the API returns an explicit configuration error.

## Tests and evaluation

Run `docker compose -f docker-compose.test.yml run --rm tests` (PostgreSQL), or `pytest -q` (SQLite; PostgreSQL-only tests are skipped). The retrieval fixture helpers in `evals/retrieval_eval.py` implement Precision@K, Recall@K, MRR, and NDCG@K against explicit labels. The included fixture labels are hand-authored preview ground truth, not production performance claims.

## Current verification

The implementation report records checks actually run in the active environment. Docker and live PostgreSQL/pgvector verification require a machine with Docker. Live Remotive/Arbeitnow ingestion can be triggered with the admin token, while the worker repeats due source runs from persistent database schedules.

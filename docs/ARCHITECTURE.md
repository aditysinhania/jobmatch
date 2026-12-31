# Architecture

```
Remotive / Arbeitnow -> worker -> PostgreSQL + pgvector <- FastAPI <- React
                                                             |
                                                          Groq (tools)
```

## Ingestion
```
fetch -> raw_pages (committed per page) -> validate -> upsert + versions + quarantine -> reconcile -> embed
                 ^ resume / replay                                        one transaction
```
Every source implements `SourceAdapter.parse`, used both for live pagination and for replay, so the two cannot drift. Each company board is its own source (`lever:acme`); boards of one provider share a request budget. `reconcile.py` owns retiring listings; its batches and items are the audit trail.

## Transformation (`transform/`)
`pipeline.derive` is a pure function of the preserved source values plus `source_fields` (the source's own labels and source-only details). Ingestion calls it for new and changed listings; `reprocess` applies it to stored rows under the source lock. `job_versions` records source changes (hashed fields, plus `source.*` entries for source-only details), `job_transforms` records normalization changes. `dedup` links cross-source copies by canonical URL, or company + title + location.

## Retrieval (`retrieval/search.py`)
- SQL filters define the candidate set.
- Keyword: stored generated `jobs.search_vector` with a GIN index (migration 0006). SQLite uses `LIKE`.
- Semantic: cosine similarity with a minimum threshold, plus word evidence for typed queries unless the similarity is very high; exact scan so filters are not lost to HNSW post-filtering.
- Fusion: Reciprocal Rank Fusion, then profile-aware scoring. If query embedding fails, search is keyword only.

## Assistant (`agent/`)
The model chooses tools; code decides constraints and wording of facts.
- `tools.py`: bounded tool registry, argument validation, enforced level and work-mode filters.
- `render.py`: builds job lists, save confirmations and skill comparisons from database rows.
- Free-text replies without tools have links removed but are otherwise the model's own.
- Provider errors return 429, 502 or 504 with a generic message; details stay in logs.

## Frontend
`App.jsx` owns saved jobs, profile, search and chat state, so all pages stay in step. Markdown is parsed into React elements (`lib/markdown.js`); no HTML from the model or listings is injected.

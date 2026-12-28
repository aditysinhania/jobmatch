# Architecture

```
Remotive / Arbeitnow -> worker -> PostgreSQL + pgvector <- FastAPI <- React
                                                             |
                                                          Groq (tools)
```

## Ingestion
Both sources implement `SourceAdapter`. The worker takes an advisory lock and a stored rate limit per source, upserts by `(source_name, source_job_id)`, commits job data, then embeds changed rows. Deactivation safeguards are described in the README.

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

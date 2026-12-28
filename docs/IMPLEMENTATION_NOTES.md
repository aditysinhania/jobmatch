# Implementation notes

## Completed
- 0a: ingestion states, rate limits, run locking, demo record removal (migrations 0003, 0004).
- 0b: sessions, production secret checks, tool argument validation, conversation history, resume merge (0005).
- 0c: server-side search and filters (0006), grounded assistant replies, computed dashboard, editable preferences, safe Markdown, frontend split into pages.

## Known limitations
- Similarity thresholds are uncalibrated and there is no labelled relevance set.
- A semantic match below the strong threshold needs shared words, so paraphrases and typos can be missed.
- The displayed signal is relative to the best result of that search.
- Experience level is inferred from English titles; unclassified listings show as "level not stated".
- Skill extraction is keyword based.
- Full-text search treats punctuated skills such as C++ and C# coarsely.
- Frontend tests cover helper functions, not components.

## Open: shrink guard (not changed)
The guard compares the unique IDs in a snapshot with **all** active rows of that source. If stale rows accumulate until active rows exceed twice a normal snapshot, every run is `partial`, so the stale rows can never be deactivated. Run `ingestion-diagnostics.sql` to check. A possible Phase 1 fix is to compare against the number of rows seen in the previous full snapshot, with tests for truncated responses. The protection stays as it is until then.

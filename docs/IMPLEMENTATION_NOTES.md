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

## Phase 1 (migration 0007, additive)
Raw storage and replay, resume, job versions, quarantine, run metrics, audited reconciliation, Greenhouse/Lever/Ashby adapters.

The old guard compared each snapshot with all active rows and could lock itself. It now compares with recent verified snapshots, and the size of a retirement is limited by approval.

Limitations:
- A board that returns no jobs, or a board removed from the configuration, keeps its jobs active.
- Board adapters are tested against documented payload shapes, not live responses.
- A shrink that repeats becomes the new baseline; approval is then the protection.
- A source with more than half invalid records is rejected as a whole.

## Phase 2 (migration 0008, additive)

Limitations:
- The location gazetteer is small; unlisted and ambiguous places (for example Cambridge) stay unknown.
- Level, work mode, skill and salary rules are English/German keyword rules. They can miss or misread phrasing; `classification` stores the basis of each label.
- After `reprocess --apply`, "Mid level" and "On-site" filters return fewer jobs, because unsupported labels become `unknown`.
- Salary is read only from explicit statements; nothing is estimated or converted.
- Deduplication is exact matching only, and is not rerun automatically.
- Source-only details (Lever pay, workplace and commitment; Arbeitnow job types) are versioned from the first time they are recorded. A change that happened before that first recording cannot be detected.
- Raw responses expire after 30 days; older jobs are reprocessed from stored columns only.

# memory-refactor (R1) proofs

**HEAD**: f0c7830 (code identical to `f0c7830`)
**Tree**: clean for src, tests, examples
**Postgres**: `pgvector/pgvector:pg17` (Docker) through `MEMHUB_TEST_DSN`
**Result**: full suite 586 passed, 3 skipped (Azure smoke, opt-in); 35 public signatures identical before and after; every feature's checks and mutations re-run below

| Feature | Checks | Mutations killed |
| --- | --- | --- |
| deepagents-backend | 29 pass, 0 fail, 0 skipped | 14 killed, 0 not |
| keyword-only | 10 pass, 0 fail, 0 skipped | 7 killed, 0 not |
| learn-from-conversation | 17 pass, 0 fail, 0 skipped | 6 killed, 0 not |
| line-check | 15 pass, 0 fail, 0 skipped | 6 killed, 0 not |
| machine-scoped-memory | 19 pass, 0 fail, 0 skipped | 6 killed, 0 not |
| maintenance-pilot | 8 pass, 0 fail, 1 skipped | 8 killed, 0 not |
| memory-on-postgres | 33 pass, 0 fail, 0 skipped | 3 killed, 0 not |
| page-view | 19 pass, 0 fail, 0 skipped | 6 killed, 0 not |
| project-defined-memory | 37 pass, 0 fail, 0 skipped | 4 killed, 0 not |
| search-and-manage | 44 pass, 0 fail, 0 skipped | 4 killed, 0 not |
| write-page | 36 pass, 0 fail, 0 skipped | 20 killed, 0 not |

| Proof | Result |
| --- | --- |
| `uv run pytest` | 586 passed, 3 skipped |
| `uv run pytest tests/test_api_signatures.py` | 2 passed (ids listed on every `Memory` call; `ScopedMemory` = same signature without them) |

Features with no `checks.md` (review, agent-integration, mlflow-backfill) are covered by the full suite only. 21 mutation entries were retargeted to the code's new location (`f0c7830`); two of them (machine-scoped-memory #2, #3) were already stale before R1.

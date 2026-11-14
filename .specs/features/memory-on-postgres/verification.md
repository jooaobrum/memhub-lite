# Memory on Postgres verification

**Verdict**: FAIL
**Mutations**: 3 - probed C3, C27, C12 (1 killed, 2 not)
**Proofs**: `proofs.md` at 0aee8b9 (code at 24dcf3f)
**Verifier**: independent sub-agent (author != verifier)

## Findings

| Finding | Evidence | Fix | Closed |
| --- | --- | --- | --- |
| The HNSW guard (door 3: HNSW only when `embedding_dim <= 2000`) is not proven: moving or removing the bound leaves every test green, while a 3,072-dim embedder (`text-embedding-3-large`, plan assumption) would then fail bootstrap | mutation `store.py: dims <= HNSW_MAX_DIMS -> dims <= HNSW_MAX_DIMS * 2` not killed by C3; with it applied, `Memory(...)` at 2001 and 3072 dims raises `psycopg.errors` from `CREATE INDEX ... USING hnsw` | add a C3 case parametrized on `embedding_dim` 2000 (HNSW index present) and 2001 / 3072 (no HNSW index, bootstrap and `add`/`get` succeed) || `9f17976` - C3 `test_bootstrap_creates_tables_indexes_and_version_hnsw_limit` (2000 / 2001 / 3072) |
| Layer precedence (AC 26 / 27) is proven only on top-level keys: a shallow merge, where a higher layer's nested key wipes a lower layer's siblings, leaves every test green | mutation `config.py: _merge deep -> out[k] = v` not killed by C27 (nor C28); with it applied, yaml `reconcile.judge_band: [0.7, 0.9]` plus env `MEMHUB_RECONCILE__DUPLICATE=0.95` resolves `judge_band` back to the default `(0.80, 0.92)` | add to C27 (or C28) a case with a nested key in yaml and a sibling nested key in env / `config=`, asserting both survive || `9f17976` - C27 `test_layer_precedence_keeps_nested_siblings` |
| C12 asserts `"2" in msg and "1" in msg`, looser than AC 11's "naming the stored version and the version this package supports": the message also carries the random prefix `t_<12 hex>`, which holds a `2` in about half of runs, so a message that dropped the stored version would still pass often (C13's `"16" in msg` has the same weakness, less often) | `tests/test_store.py` `test_newer_schema_refused`: `assert "2" in str(err.value) and "1" in str(err.value)`; observed message `tables under 't_3d81e4759903' are at schema version 2; this memhub-lite supports up to version 1: ...` | assert on the phrases, e.g. `"schema version 2" in msg and "version 1" in msg` (and `"16-dimension"` / `"is 1536"` in C13) || `9f17976` - C12 / C13 assert `schema version 2`, `up to version 1`, `16-dimension`, `is 1536` |

## Mutations injected

| Mutation | Proof | Killed |
| --- | --- | --- |
| C3: HNSW guard bound 2000 -> 4000 | `tests/test_store.py -k bootstrap_creates_tables_indexes_and_version` | no |
| C27: layer merge shallow | `tests/test_config.py -k layer_precedence` | no |
| C12: newer-schema bound shifted by one (version 2 accepted) | `tests/test_store.py -k newer_schema_refused` | yes |

## Own examples (run at HEAD, throwaway, not kept)

- `embedding_dim` at 2000 / 2001 / 3072 (the plan names only 16 in tests and 3072 in prose): bootstrap, `add`, `get` succeed; HNSW present at 2000, absent at 2001 and 3072. Holds at HEAD.
- Nested settings across layers: yaml `reconcile.judge_band` + `search.hybrid: false`, env `MEMHUB_RECONCILE__DUPLICATE=0.95`, `config={"search": {"min_similarity": 0.5}}` -> all four values kept. Holds at HEAD.

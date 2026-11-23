# keyword-only proofs

**HEAD**: 6538f80
**Tree**: clean
**Postgres**: `pgvector/pgvector:pg17` (Docker) through `MEMHUB_TEST_DSN`
**Result**: 10 pass, 0 fail, 0 skipped; mutations 7 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_no_embedder.py -k "test_no_embedder_stores_null_vectors"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/test_no_embedder.py -k "test_keyword_search or test_config_hybrid_false_still_keyword"` | 2 | 2 | pass |
| C3 | `uv run pytest tests/test_no_embedder.py -k "test_common_keyword_kept_without_vectors"` | 1 | 1 | pass |
| C4 | `uv run pytest tests/test_no_embedder.py -k "test_hybrid_false_needs_an_embedder"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/test_no_embedder.py -k "test_widened_keyword_search"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_no_embedder.py -k "test_same_text_merges_similar_text_does_not or test_keyed_slot_without_vectors"` | 2 | 2 | pass |
| C7 | `uv run pytest tests/test_no_embedder.py -k "test_rejected_repeat_by_text"` | 1 | 1 | pass |
| C8 | `uv run pytest tests/test_no_embedder.py -k "test_deepagents_backend_without_embedder"` | 1 | 1 | pass |
| C9 | `uv run pytest tests/test_no_embedder.py -k "test_embedder_added_later"` | 1 | 1 | pass |
| C10 | `uv run pytest tests/test_search.py tests/test_reconcile.py tests/test_subjects.py tests/test_propose.py` | 119 | 119 | pass |
| Build | `uv run ruff check src tests examples` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

| Mutation | Location | Killed |
| --- | --- | --- |
| a missing embedder still writes a vector (C1) | `src/memhub_lite/memory.py:249` | yes |
| keyword-only search follows hybrid (C2) | `src/memhub_lite/search.py:105` | yes |
| keyword-only drops common keywords (C3) | `src/memhub_lite/search.py:110` | yes |
| hybrid=False with no embedder is not refused (C4) | `src/memhub_lite/memory.py:665` | yes |
| a None similarity reaches the duplicate test (C6) | `src/memhub_lite/reconcile.py:86` | yes |
| a None similarity reaches the rejected threshold (C7) | `src/memhub_lite/memory.py:452` | yes |
| the vector leg reads NULL-vector rows (C9) | `src/memhub_lite/store.py:256` | yes |

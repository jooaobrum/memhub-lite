# maintenance-pilot proofs

**HEAD**: 1d0b6ad
**Tree**: clean
**Postgres**: `pgvector/pgvector:pg17` (Docker) through `MEMHUB_TEST_DSN`; every proof also runs with `-p no:cacheprovider`
**Result**: 8 pass, 0 fail, 1 skipped; mutations 8 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_example_memory.py -k "test_entra_connection_uses_a_fresh_token"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/test_example_memory.py -k "test_build_memory_on_entra_connection or test_build_agent_reads_memory"` | 2 | 2 | pass |
| C3 | `uv run pytest tests/e2e/test_simulation.py -k "test_scenario_1"` | 1 | 1 | pass |
| C4 | `uv run pytest tests/e2e/test_simulation.py -k "test_scenario_2"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/e2e/test_simulation.py -k "test_scenario_3"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/e2e/test_simulation.py -k "test_gap_profile_without_machine"` | 1 | 1 | pass |
| C7 | `uv run pytest tests/smoke -rs` | 3 | 0 | skip (opt-in, not run) |
| C8 | `uv run pytest tests/test_example_memory.py -k "test_size_budget"` | 1 | 1 | pass |
| C9 | `uv run pytest tests/test_example_memory.py -k "test_entra_connection_in_a_pool"` | 1 | 1 | pass |
| Build | `uv run ruff check src tests examples` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

| Mutation | Location | Killed |
| --- | --- | --- |
| no Entra token as the password (C1) | `examples/maintenance/memory.py:38` | yes |
| build_memory ignores the example memory.md (C2) | `examples/maintenance/memory.py:48` | yes |
| overlapping machines compared across runs (C3 step 7) | `src/memhub_lite/reconcile.py:51` | yes |
| a 0.94 duplicate is not merged (C4 C7) | `src/memhub_lite/reconcile.py:86` | yes |
| delete_all erases the user's workspace rows too (C5 #9) | `src/memhub_lite/store.py:394` | yes |
| a person's slot is overwritten (C5 #8) | `src/memhub_lite/reconcile.py:80` | yes |
| finding 13 / C2: build_agent ignores the context's plant | `examples/maintenance/memory.py:61` | yes |
| finding 13 / C2: build_agent ignores the context's user | `examples/maintenance/memory.py:62` | yes |

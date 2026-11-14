# memory-on-postgres proofs

**HEAD**: c50b9ef
**Tree**: clean
**Result**: 35 pass, 0 fail; mutations 3 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_packaging.py -k "clean_install_exports_and_three_dependencies"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/test_packaging.py -k "no_forbidden_modules_after_calls"` | 1 | 1 | pass |
| C3 | `uv run pytest tests/test_store.py -k "bootstrap_creates_tables_indexes_and_version"` | 4 | 4 | pass |
| C4 | `uv run pytest tests/test_store.py -k "bootstrap_twice_is_noop"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/test_store.py -k "concurrent_bootstrap"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_memory_api.py -k "db_type_check"` | 4 | 4 | pass |
| C7 | `uv run pytest tests/test_memory_api.py -k "model_type_check"` | 2 | 2 | pass |
| C8 | `uv run pytest tests/test_memory_api.py -k "never_closes_db"` | 1 | 1 | pass |
| C9 | `uv run pytest tests/test_memory_api.py -k "borrowed_transaction"` | 1 | 1 | pass |
| C10 | `uv run pytest tests/test_config.py -k "table_prefix_rule"` | 5 | 5 | pass |
| C11 | `uv run pytest tests/test_store.py -k "older_schema_upgraded"` | 1 | 1 | pass |
| C12 | `uv run pytest tests/test_store.py -k "newer_schema_refused"` | 1 | 1 | pass |
| C13 | `uv run pytest tests/test_store.py -k "embedding_dim_mismatch"` | 1 | 1 | pass |
| C14 | `uv run pytest tests/test_memory_api.py -k "embed_length_mismatch"` | 1 | 1 | pass |
| C15 | `uv run pytest tests/test_memory_api.py -k "add_text_through_scope"` | 1 | 1 | pass |
| C16 | `uv run pytest tests/test_memory_api.py -k "add_calls_embedder_once"` | 2 | 2 | pass |
| C17 | `uv run pytest tests/test_memory_api.py -k "no_embedding_returned"` | 1 | 1 | pass |
| C18 | `uv run pytest tests/test_memory_api.py -k "workspace_add_is_candidate"` | 1 | 1 | pass |
| C19 | `uv run pytest tests/test_memory_api.py -k "add_input_rule"` | 7 | 7 | pass |
| C20 | `uv run pytest tests/test_memory_api.py -k "get_returns_record"` | 1 | 1 | pass |
| C21 | `uv run pytest tests/test_memory_api.py -k "history_orders_versions"` | 1 | 1 | pass |
| C22 | `uv run pytest tests/test_memory_api.py -k "visibility_rule"` | 1 | 1 | pass |
| C23 | `uv run pytest tests/test_memory_api.py -k "get_candidate_not_found"` | 1 | 1 | pass |
| C24 | `uv run pytest tests/test_memory_api.py -k "scope_required_ids"` | 1 | 1 | pass |
| C25 | `uv run pytest tests/test_memory_api.py -k "unscoped_missing_id_no_sql"` | 9 | 9 | pass |
| C26 | `uv run pytest tests/test_memory_api.py -k "unscoped_equals_scoped"` | 1 | 1 | pass |
| C27 | `uv run pytest tests/test_config.py -k "layer_precedence"` | 2 | 2 | pass |
| C28 | `uv run pytest tests/test_config.py -k "env_nested_yaml_scalars"` | 1 | 1 | pass |
| C29 | `uv run pytest tests/test_config.py -k "config_argument_forms"` | 1 | 1 | pass |
| C30 | `uv run pytest tests/test_config.py -k "missing_config_path"` | 1 | 1 | pass |
| C31 | `uv run pytest tests/test_config.py -k "unknown_keys"` | 6 | 6 | pass |
| C32 | `uv run pytest tests/test_config.py -k "invalid_value_names_layer"` | 1 | 1 | pass |
| C33 | `uv run pytest tests/test_conftest.py -k "postgres_fixture_rule"` | 4 | 4 | pass |
| Build | `uv run ruff check src tests` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

| Mutation | Location | Killed |
| --- | --- | --- |
| C3: HNSW guard bound 2000 -> 4000 (3072-dim bootstrap would fail) | `src/memhub_lite/store.py:131` | yes |
| C27: layer merge shallow - a higher layer's nested key drops lower siblings | `src/memhub_lite/config.py:105` | yes |
| C12: newer-schema bound shifted by one (version 2 accepted) | `src/memhub_lite/store.py:92` | yes |

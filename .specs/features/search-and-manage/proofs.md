# search-and-manage proofs

**HEAD**: 8434602
**Tree**: clean
**Result**: 51 pass, 0 fail; mutations 4 killed, 0 not
**Full suite at HEAD**: 345 passed (`uv run pytest`, Postgres 17 + pgvector in Docker)

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_search.py -k "code_found_by_keyword"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/test_search.py -k "matched_by_vector_and_both"` | 1 | 1 | pass |
| C3 | `uv run pytest tests/test_search.py -k "hit_shape"` | 1 | 1 | pass |
| C4 | `uv run pytest tests/test_filters.py -k "whole_token_match"` | 6 | 6 | pass |
| C4 | `uv run pytest tests/test_search.py -k "keyword_leg_whole_token"` | 4 | 4 | pass |
| C5 | `uv run pytest tests/test_filters.py -k "fusion_order"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_filters.py -k "max_df"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_search.py -k "max_df_over_searchable_rows"` | 1 | 1 | pass |
| C7 | `uv run pytest tests/test_filters.py -k "min_similarity_vector_only"` | 1 | 1 | pass |
| C7 | `uv run pytest tests/test_search.py -k "min_similarity_keeps_keyword_hits or min_similarity_boundary_is_inclusive"` | 2 | 2 | pass |
| C8 | `uv run pytest tests/test_search.py -k "search_visibility"` | 1 | 1 | pass |
| C9 | `uv run pytest tests/test_search.py -k "top_k_rules"` | 4 | 4 | pass |
| C10 | `uv run pytest tests/test_search.py -k "query_rules"` | 4 | 4 | pass |
| C11 | `uv run pytest tests/test_search.py -k "one_embedding_per_search"` | 2 | 2 | pass |
| C12 | `uv run pytest tests/test_search.py -k "filter_inside_query_fills_top_k"` | 2 | 2 | pass |
| C13 | `uv run pytest tests/test_search.py -k "entities_containment"` | 1 | 1 | pass |
| C14 | `uv run pytest tests/test_search.py -k "entity_id_operators"` | 3 | 3 | pass |
| C15 | `uv run pytest tests/test_search.py -k "entity_type_filter"` | 1 | 1 | pass |
| C16 | `uv run pytest tests/test_search.py -k "types_filter"` | 1 | 1 | pass |
| C17 | `uv run pytest tests/test_search.py -k "areas_filter"` | 1 | 1 | pass |
| C18 | `uv run pytest tests/test_search.py -k "observed_at_bounds"` | 5 | 5 | pass |
| C19 | `uv run pytest tests/test_search.py -k "content_contains"` | 1 | 1 | pass |
| C20 | `uv run pytest tests/test_search.py -k "combinators"` | 1 | 1 | pass |
| C21 | `uv run pytest tests/test_search.py -k "filters_as_json_text"` | 1 | 1 | pass |
| C22 | `uv run pytest tests/test_filters.py -k "malformed_filters"` | 10 | 10 | pass |
| C22 | `uv run pytest tests/test_search.py -k "bad_filter_before_sql"` | 12 | 12 | pass |
| C23 | `uv run pytest tests/test_filters.py -k "undeclared_names"` | 5 | 5 | pass |
| C24 | `uv run pytest tests/test_manage.py -k "get_all_lists_visible_active"` | 1 | 1 | pass |
| C25 | `uv run pytest tests/test_manage.py -k "get_all_status"` | 1 | 1 | pass |
| C26 | `uv run pytest tests/test_manage.py -k "get_all_filters"` | 1 | 1 | pass |
| C27 | `uv run pytest tests/test_manage.py -k "update_own_user_memory"` | 1 | 1 | pass |
| C28 | `uv run pytest tests/test_manage.py -k "update_merges_fields"` | 1 | 1 | pass |
| C29 | `uv run pytest tests/test_manage.py -k "update_refusals"` | 3 | 3 | pass |
| C30 | `uv run pytest tests/test_manage.py -k "update_carries_fields"` | 1 | 1 | pass |
| C31 | `uv run pytest tests/test_manage.py -k "update_workspace_needs_approver"` | 1 | 1 | pass |
| C32 | `uv run pytest tests/test_manage.py -k "update_not_found"` | 1 | 1 | pass |
| C33 | `uv run pytest tests/test_manage.py -k "concurrent_updates"` | 1 | 1 | pass |
| C34 | `uv run pytest tests/test_manage.py -k "soft_delete_archives"` | 1 | 1 | pass |
| C35 | `uv run pytest tests/test_manage.py -k "hard_delete"` | 3 | 3 | pass |
| C36 | `uv run pytest tests/test_manage.py -k "delete_permissions"` | 1 | 1 | pass |
| C37 | `uv run pytest tests/test_manage.py -k "delete_all_erases_user_rows"` | 1 | 1 | pass |
| C38 | `uv run pytest tests/test_manage.py -k "delete_all_no_role_and_empty"` | 1 | 1 | pass |
| C39 | `uv run pytest tests/test_filters.py -k "builtin_stopwords"` | 1 | 1 | pass |
| C40 | `uv run pytest tests/test_filters.py -k "project_stopwords"` | 1 | 1 | pass |
| C40 | `uv run pytest tests/test_search.py -k "project_stopwords_setting"` | 1 | 1 | pass |
| C41 | `uv run pytest tests/test_search.py -k "hybrid_per_call"` | 1 | 1 | pass |
| C42 | `uv run pytest tests/test_search.py -k "no_keyword_left"` | 1 | 1 | pass |
| C43 | `uv run pytest tests/test_packaging.py -k "stopwords_in_wheel"` | 1 | 1 | pass |
| C44 | `uv run pytest tests/test_manage.py -k "public_surface"` | 5 | 5 | pass |
| Build | `uv run ruff check src tests` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

Each mutation is applied to the source, its proof is run, and the source is restored. Killed = the proof fails.

| Mutation | Location | Killed |
| --- | --- | --- |
| C6 max_df <= 0.5 -> < 0.5 | `src/memhub_lite/search.py:64` | yes |
| C18 bare-date lte covers its whole day -> stops at midnight | `src/memhub_lite/filters.py:304` | yes |
| C8 search sees only own user rows -> every user's rows | `src/memhub_lite/store.py:197` | yes |
| C7 vector hit at exactly min_similarity kept -> dropped | `src/memhub_lite/search.py:97` | yes |

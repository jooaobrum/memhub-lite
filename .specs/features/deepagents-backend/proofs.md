# deepagents-backend proofs

**HEAD**: 1d0b6ad
**Tree**: clean
**Postgres**: `pgvector/pgvector:pg17` (Docker) through `MEMHUB_TEST_DSN`; every proof also runs with `-p no:cacheprovider`
**Result**: 29 pass, 0 fail, 0 skipped; mutations 14 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s1_reading"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_backend_folders_and_ids"` | 1 | 1 | pass |
| C3 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_backend_uses_public_names_only"` | 1 | 1 | pass |
| C4 | `uv run pytest tests/test_packaging.py -k "test_deepagents_extra"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/test_project.py tests/test_example_app.py tests/test_example_review.py tests/test_backfill.py -k "maintenance or example or twenty"` | 5 | 5 | pass |
| C6 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s2_personal_line"` | 1 | 1 | pass |
| C7 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s3_team_line_waits"` | 1 | 1 | pass |
| C8 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s4_no_review_saved_at_once"` | 1 | 1 | pass |
| C9 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s5_flag"` | 1 | 1 | pass |
| C10 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s6_edits_keep_the_id"` | 1 | 1 | pass |
| C11 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s7_removals"` | 1 | 1 | pass |
| C12 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s8_guards"` | 1 | 1 | pass |
| C13 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s9_stale_write"` | 1 | 1 | pass |
| C14 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s10_grep_and_glob"` | 1 | 1 | pass |
| C15 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s11_rejected_before"` | 1 | 1 | pass |
| C16 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s12_personal_needs_review"` | 1 | 1 | pass |
| C17 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s13_edit_file_change_and_remove_in_one_turn"` | 1 | 1 | pass |
| C18 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s14_shared_memory"` | 1 | 1 | pass |
| C19 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s15_widen_never_copy"` | 1 | 1 | pass |
| C20 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s16_remove_from_one_machine"` | 1 | 1 | pass |
| C21 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s17_model_lines"` | 1 | 1 | pass |
| C22 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s18_cause"` | 1 | 1 | pass |
| C23 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s19_new_machine_page"` | 1 | 1 | pass |
| C24 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s20_general"` | 1 | 1 | pass |
| C25 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_long_page_read_whole_and_written_back"` | 1 | 1 | pass |
| C26 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_assistant_only_quote_from_the_graph_is_a_flag"` | 1 | 1 | pass |
| C27 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_content_blocks_from_the_graph"` | 1 | 1 | pass |
| C28 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_grep_path_and_read_offset"` | 1 | 1 | pass |
| C29 | `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_edit_reports_occurrences"` | 1 | 1 | pass |
| Build | `uv run ruff check src tests examples` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

| Mutation | Location | Killed |
| --- | --- | --- |
| the user folder serves the team's memory (C6) | `examples/maintenance/deepagents_backend.py:146` | yes |
| result lines dropped from WriteResult.path (C2, C6) | `examples/maintenance/deepagents_backend.py:61` | yes |
| the quote check never sees the conversation (C6) | `examples/maintenance/deepagents_backend.py:122` | yes |
| an id with .. may name a folder (C2) | `examples/maintenance/deepagents_backend.py:143` | yes |
| run_id is not the thread id (C6) | `examples/maintenance/deepagents_backend.py:137` | yes |
| delete is not refused (C12) | `examples/maintenance/deepagents_backend.py:295` | yes |
| a write outside the caller's folders goes to the team folder (C1, C2) | `examples/maintenance/deepagents_backend.py:196` | yes |
| finding 1 / C25: pages cut at read_file's limit | `examples/maintenance/deepagents_backend.py:209` | yes |
| finding 10 / C26: the agent's own words count as the user's | `examples/maintenance/deepagents_backend.py:97` | yes |
| finding 10 / C27: content blocks are not read | `examples/maintenance/deepagents_backend.py:102` | yes |
| finding 10 / C28: grep ignores its path | `examples/maintenance/deepagents_backend.py:227` | yes |
| finding 10 / C28: grep ignores max_count | `examples/maintenance/deepagents_backend.py:234` | yes |
| finding 10 / C2: an id with / may name a folder | `examples/maintenance/deepagents_backend.py:143` | yes |
| finding 11 / C29: edit always reports 1 occurrence | `examples/maintenance/deepagents_backend.py:290` | yes |

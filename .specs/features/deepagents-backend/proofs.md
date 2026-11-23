# deepagents-backend proofs

**HEAD**: a8004cc
**Tree**: dirty
**Result**: 24 pass, 0 fail; mutations 7 killed, 0 not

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
| delete is not refused (C12) | `examples/maintenance/deepagents_backend.py:292` | yes |
| a write outside the caller's folders goes to the team folder (C1, C2) | `examples/maintenance/deepagents_backend.py:196` | yes |

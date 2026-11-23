# write-page proofs

**HEAD**: 512b111
**Tree**: dirty
**Result**: 25 pass, 0 fail; mutations 10 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_write_page.py -k "test_new_line_saved or test_new_line_agent_id_given"` | 2 | 2 | pass |
| C2 | `uv run pytest tests/test_write_page.py -k "test_new_line_pending_team"` | 1 | 1 | pass |
| C3 | `uv run pytest tests/test_write_page.py -k "test_review_rule_personal_and_team"` | 1 | 1 | pass |
| C4 | `uv run pytest tests/test_write_page.py -k "test_flag_when_nobody_said_it or test_flag_type_in_personal_folder"` | 5 | 5 | pass |
| C5 | `uv run pytest tests/test_write_page.py -k "test_refusals_from_the_check"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_write_page.py -k "test_rejected_repeat_refused"` | 1 | 1 | pass |
| C7 | `uv run pytest tests/test_write_page.py -k "test_known_line_changes_nothing"` | 1 | 1 | pass |
| C8 | `uv run pytest tests/test_write_page.py -k "test_widen_saved"` | 2 | 2 | pass |
| C9 | `uv run pytest tests/test_write_page.py -k "test_widen_pending_then_approved"` | 1 | 1 | pass |
| C10 | `uv run pytest tests/test_write_page.py -k "test_widen_needs_same_type"` | 1 | 1 | pass |
| C11 | `uv run pytest tests/test_write_page.py -k "test_edit_keeps_id_saved"` | 1 | 1 | pass |
| C12 | `uv run pytest tests/test_write_page.py -k "test_edit_team_waits_then_supersedes"` | 1 | 1 | pass |
| C13 | `uv run pytest tests/test_write_page.py -k "test_edit_personal_needs_review"` | 1 | 1 | pass |
| C14 | `uv run pytest tests/test_write_page.py -k "test_edit_nobody_said_is_flag"` | 1 | 1 | pass |
| C15 | `uv run pytest tests/test_write_page.py -k "test_suffix_change or test_suffix_on_a_cause_page"` | 3 | 3 | pass |
| C16 | `uv run pytest tests/test_write_page.py -k "test_remove_from_one_subject"` | 2 | 2 | pass |
| C17 | `uv run pytest tests/test_write_page.py -k "test_remove_last_subject_waits_then_archived or test_remove_on_general_archives"` | 2 | 2 | pass |
| C18 | `uv run pytest tests/test_write_page.py -k "test_model_lines_refused_on_machine_page"` | 1 | 1 | pass |
| C19 | `uv run pytest tests/test_write_page.py -k "test_id_changed_refused"` | 2 | 2 | pass |
| C20 | `uv run pytest tests/test_write_page.py -k "test_page_chrome_is_no_change"` | 1 | 1 | pass |
| C21 | `uv run pytest tests/test_write_page.py -k "test_stale_whole_write"` | 1 | 1 | pass |
| C22 | `uv run pytest tests/test_write_page.py -k "test_new_page_for_new_subject or test_write_to_non_page_refused"` | 7 | 7 | pass |
| C23 | `uv run pytest tests/test_write_page.py -k "test_write_inputs"` | 1 | 1 | pass |
| C24 | `uv run pytest tests/test_write_page.py -k "test_one_transaction or test_race_on_a_version_rolls_back or test_line_moved_since_read_is_refused"` | 3 | 3 | pass |
| C25 | `uv run pytest tests/test_write_page.py -k "test_model_calls_per_line"` | 1 | 1 | pass |
| Build | `uv run ruff check src tests examples` | - | - | FAIL |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

| Mutation | Location | Killed |
| --- | --- | --- |
| widen re-adds subjects the memory already has (C8) | `src/memhub_lite/memory.py:903` | yes |
| page writes ignore the project review rule (C2, C3) | `src/memhub_lite/memory.py:802` | yes |
| an id-changed line is also read as a removal (C19) | `src/memhub_lite/pages.py:393` | yes |
| removing a From model line archives the model's memory (C18) | `src/memhub_lite/pages.py:406` | yes |
| removing a shared line archives it for every subject (C16) | `src/memhub_lite/memory.py:965` | yes |
| a whole write is never stale (C21) | `src/memhub_lite/memory.py:740` | yes |
| an edit may change a keyed fact's key (C11) | `src/memhub_lite/memory.py:934` | yes |
| each write of a page is its own transaction (C24) | `src/memhub_lite/store.py:90` | yes |
| the caller's agent_id is replaced by deepagents (C1) | `src/memhub_lite/memory.py:808` | yes |
| a `· cause` suffix id is stored as a plain subject (C15) | `src/memhub_lite/pages.py:366` | yes |

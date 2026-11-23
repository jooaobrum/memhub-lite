# machine-scoped-memory proofs

**HEAD**: 8434602
**Tree**: clean
**Result**: 28 pass, 0 fail; mutations 6 killed, 0 not
**Full suite at HEAD**: 345 passed (`uv run pytest`, Postgres 17 + pgvector in Docker)

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_subjects.py -k "entities_evidence_stored"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/test_subjects.py -k "entity_rule_refused"` | 5 | 5 | pass |
| C3 | `uv run pytest tests/test_subjects.py -k "evidence_rule_refused"` | 4 | 4 | pass |
| C4 | `uv run pytest tests/test_subjects.py -k "different_machines_stay_apart"` | 2 | 2 | pass |
| C4 | `uv run pytest tests/test_reconcile.py -k "different_machines_never_compared"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/test_subjects.py -k "tag_entities_do_not_separate"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/test_reconcile.py -k "tag_entities_do_not_separate"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_subjects.py -k "no_subject_compared_with_no_subject"` | 1 | 1 | pass |
| C7 | `uv run pytest tests/test_subjects.py -k "fix_on_two_machines_found_from_either"` | 1 | 1 | pass |
| C8 | `uv run pytest tests/test_subjects.py -k "duplicate_merges_evidence_only or duplicate_by_similarity_keeps_content"` | 2 | 2 | pass |
| C8 | `uv run pytest tests/test_reconcile.py -k "same_text_and_duplicate_threshold or evidence_once"` | 2 | 2 | pass |
| C9 | `uv run pytest tests/test_subjects.py -k "same_run_superset_adds_subjects"` | 1 | 1 | pass |
| C9 | `uv run pytest tests/test_reconcile.py -k "overlap_only_in_one_run"` | 4 | 4 | pass |
| C10 | `uv run pytest tests/test_subjects.py -k "different_run_overlap_not_compared"` | 1 | 1 | pass |
| C11 | `uv run pytest tests/test_subjects.py -k "judge_band or judge_not_called_below_band"` | 4 | 4 | pass |
| C11 | `uv run pytest tests/test_reconcile.py -k "judge"` | 6 | 6 | pass |
| C12 | `uv run pytest tests/test_subjects.py -k "update_routing or update_over_pending_candidate"` | 2 | 2 | pass |
| C13 | `uv run pytest tests/test_subjects.py -k "keyed_slots_per_machine"` | 1 | 1 | pass |
| C13 | `uv run pytest tests/test_reconcile.py -k "keyed_slot"` | 2 | 2 | pass |
| C14 | `uv run pytest tests/test_subjects.py -k "keyed_slot_merge_and_update"` | 1 | 1 | pass |
| C15 | `uv run pytest tests/test_subjects.py -k "person_slot_conflict"` | 1 | 1 | pass |
| C15 | `uv run pytest tests/test_reconcile.py -k "keyed_slot"` | 2 | 2 | pass |
| C16 | `uv run pytest tests/test_subjects.py -k "update_marks_person"` | 1 | 1 | pass |
| C17 | `uv run pytest tests/test_subjects.py -k "widen_tiers or widen_cut_at_top_k"` | 2 | 2 | pass |
| C18 | `uv run pytest tests/test_subjects.py -k "widen_rules"` | 4 | 4 | pass |
| C19 | `uv run pytest tests/test_subjects.py -k "no_widen_tier_none"` | 1 | 1 | pass |
| Build | `uv run ruff check src tests examples` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

Each mutation is applied to the source, its proof is run, and the source is restored. Killed = the proof fails.

| Mutation | Location | Killed |
| --- | --- | --- |
| C10 overlapping sets compared in one run only -> in any run | `src/memhub_lite/reconcile.py:51` | yes |
| C8 duplicate at >= 0.92 -> > 0.92 | `src/memhub_lite/reconcile.py:85` | yes |
| C15 a person's slot conflicts -> is overwritten | `src/memhub_lite/reconcile.py:59` | yes |
| C12 workspace UPDATE keeps the active version -> archives it | `src/memhub_lite/memory.py:287` | yes |
| C17 general tier searched -> skipped | `src/memhub_lite/search.py:115` | yes |
| C9 same-run merge adds machines -> keeps the old set | `src/memhub_lite/reconcile.py:65` | yes |

# line-check proofs

**HEAD**: c59f495
**Tree**: clean
**Result**: 17 pass, 0 fail; mutations 6 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_line_check.py -k "said_by_user_becomes_memory"` | 3 | 3 | pass |
| C2 | `uv run pytest tests/test_line_check.py -k "quote_in_user_and_assistant"` | 1 | 1 | pass |
| C3 | `uv run pytest tests/test_line_check.py -k "one_call_and_prompt"` | 1 | 1 | pass |
| C4 | `uv run pytest tests/test_line_check.py -k "subjects_become_entities"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/test_line_check.py -k "assistant_only"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_line_check.py -k "ungrounded"` | 3 | 3 | pass |
| C7 | `uv run pytest tests/test_line_check.py -k "injection"` | 2 | 2 | pass |
| C8 | `uv run pytest tests/test_line_check.py -k "field_reasons"` | 3 | 3 | pass |
| C9 | `uv run pytest tests/test_line_check.py -k "offered_types"` | 1 | 1 | pass |
| C10 | `uv run pytest tests/test_line_check.py -k "no_type_for_scope"` | 1 | 1 | pass |
| C11 | `uv run pytest tests/test_line_check.py -k "nothing_said"` | 5 | 5 | pass |
| C12 | `uv run pytest tests/test_line_check.py -k "null_answer"` | 1 | 1 | pass |
| C13 | `uv run pytest tests/test_line_check.py -k "retry_once or fails_twice"` | 4 | 4 | pass |
| C14 | `uv run pytest tests/test_line_check.py -k "bad_inputs"` | 6 | 6 | pass |
| C15 | `uv run pytest tests/test_line_check.py -k "remember_context_setting"` | 4 | 4 | pass |
| Build | `uv run ruff check src tests examples` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

| Mutation | Location | Killed |
| --- | --- | --- |
| C2 quote cites assistant before user | `src/memhub_lite/extract.py:258` | yes |
| C11 window one message too wide | `src/memhub_lite/extract.py:297` | yes |
| C9 a type with no scopes is not offered | `src/memhub_lite/extract.py:291` | yes |
| C13 retried twice instead of once | `src/memhub_lite/extract.py:266` | yes |
| C4 subject id not upper-cased | `src/memhub_lite/schema.py:326` | yes |
| finding 1: quote matched raw, not case- and spacing-folded | `src/memhub_lite/extract.py:260` | yes |

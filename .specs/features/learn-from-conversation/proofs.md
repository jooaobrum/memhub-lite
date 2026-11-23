# learn-from-conversation proofs

**HEAD**: 8434602
**Tree**: clean
**Result**: 19 pass, 0 fail; mutations 6 killed, 0 not
**Full suite at HEAD**: 345 passed (`uv run pytest`, Postgres 17 + pgvector in Docker)

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_pipeline.py -k "scenario_2"` | 2 | 2 | pass |
| C2 | `uv run pytest tests/test_pipeline.py -k "scenario_2"` | 2 | 2 | pass |
| C3 | `uv run pytest tests/test_pipeline.py -k "ungrounded or one_good_quote_is_enough"` | 4 | 4 | pass |
| C4 | `uv run pytest tests/test_pipeline.py -k "assistant_only"` | 1 | 1 | pass |
| C5 | `uv run pytest tests/test_pipeline.py -k "injection"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_pipeline.py -k "field_reasons"` | 4 | 4 | pass |
| C7 | `uv run pytest tests/test_pipeline.py -k "entity_and_area_reasons"` | 1 | 1 | pass |
| C8 | `uv run pytest tests/test_pipeline.py -k "entities_default_not_override"` | 1 | 1 | pass |
| C9 | `uv run pytest tests/test_pipeline.py -k "observed_at"` | 2 | 2 | pass |
| C10 | `uv run pytest tests/test_pipeline.py -k "bad_timestamp"` | 2 | 2 | pass |
| C11 | `uv run pytest tests/test_pipeline.py -k "slices"` | 5 | 5 | pass |
| C12 | `uv run pytest tests/test_pipeline.py -k "segment_setting"` | 5 | 5 | pass |
| C13 | `uv run pytest tests/test_pipeline.py -k "retry_once"` | 3 | 3 | pass |
| C14 | `uv run pytest tests/test_pipeline.py -k "bad_output_twice"` | 1 | 1 | pass |
| C15 | `uv run pytest tests/test_pipeline.py -k "message_rules or list_without_infer_refused"` | 6 | 6 | pass |
| C16 | `uv run pytest tests/test_pipeline.py -k "text_with_infer"` | 1 | 1 | pass |
| C17 | `uv run pytest tests/test_example_app.py -k "example_app_runs"` | 1 | 1 | pass |
| Build | `uv run ruff check src tests examples` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

Each mutation is applied to the source, its proof is run, and the source is restored. Killed = the proof fails.

| Mutation | Location | Killed |
| --- | --- | --- |
| C4 every quote from the assistant -> any quote | `src/memhub_lite/extract.py:180` | yes |
| C8 entities= is a default -> an override | `src/memhub_lite/extract.py:174` | yes |
| C9 newest quoted timestamp -> oldest | `src/memhub_lite/extract.py:190` | yes |
| C13 one retry -> none | `src/memhub_lite/extract.py:117` | yes |
| C11 at most max user turns per slice -> one more | `src/memhub_lite/extract.py:67` | yes |
| C3 quote must be in its message -> any text passes | `src/memhub_lite/extract.py:177` | yes |

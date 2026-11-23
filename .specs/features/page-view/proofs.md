# page-view proofs

**HEAD**: 6ef9e53
**Tree**: clean
**Result**: 20 pass, 0 fail; mutations 0 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_pages.py -k "team_and_personal_folders"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/test_pages.py -k "only_active_rows"` | 1 | 1 | pass |
| C3 | `uv run pytest tests/test_pages.py -k "page_exists or not_found_paths"` | 10 | 10 | pass |
| C4 | `uv run pytest tests/test_pages.py -k "readme"` | 2 | 2 | pass |
| C5 | `uv run pytest tests/test_pages.py -k "subject_ids_normalised"` | 1 | 1 | pass |
| C6 | `uv run pytest tests/test_pages.py -k "shared_memory_suffixes"` | 1 | 1 | pass |
| C7 | `uv run pytest tests/test_pages.py -k "sections_follow_memory_md"` | 1 | 1 | pass |
| C8 | `uv run pytest tests/test_pages.py -k "line_format or short_ids"` | 2 | 2 | pass |
| C9 | `uv run pytest tests/test_pages.py -k "tags_by_provenance"` | 1 | 1 | pass |
| C10 | `uv run pytest tests/test_pages.py -k "evidence_role"` | 1 | 1 | pass |
| C11 | `uv run pytest tests/test_pages.py -k "header"` | 1 | 1 | pass |
| C12 | `uv run pytest tests/test_pages.py -k "from_model"` | 1 | 1 | pass |
| C13 | `uv run pytest tests/test_pages.py -k "model_page_units"` | 1 | 1 | pass |
| C14 | `uv run pytest tests/test_pages.py -k "pending_section"` | 1 | 1 | pass |
| C15 | `uv run pytest tests/test_pages.py -k "stamp"` | 1 | 1 | pass |
| C16 | `uv run pytest tests/test_pages.py -k "sample_machine_page"` | 1 | 1 | pass |
| C17 | `uv run pytest tests/test_pages.py -k "render_inputs"` | 1 | 1 | pass |
| C18 | `uv run pytest tests/test_pages.py -k "render_reads_only"` | 1 | 1 | pass |
| Build | `uv run ruff check src tests examples` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

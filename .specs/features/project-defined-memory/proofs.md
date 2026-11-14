# project-defined-memory proofs

**HEAD**: 52d5f82
**Tree**: clean
**Result**: 39 pass, 0 fail; mutations 4 killed, 0 not

| Check | Proof | Ran | Passed | Result |
| --- | --- | --- | --- | --- |
| C1 | `uv run pytest tests/test_project.py -k "maintenance_file_loads"` | 1 | 1 | pass |
| C2 | `uv run pytest tests/test_project.py -k "memory_path_resolution"` | 1 | 1 | pass |
| C3 | `uv run pytest tests/test_project.py -k "missing_memory_file"` | 1 | 1 | pass |
| C4 | `uv run pytest tests/test_project.py -k "no_types_refused"` | 3 | 3 | pass |
| C5 | `uv run pytest tests/test_project.py -k "unknown_frontmatter_key"` | 2 | 2 | pass |
| C6 | `uv run pytest tests/test_project.py -k "broken_frontmatter"` | 3 | 3 | pass |
| C7 | `uv run pytest tests/test_project.py -k "review_from_memory_file"` | 1 | 1 | pass |
| C8 | `uv run pytest tests/test_project.py -k "frontmatter_value_rules"` | 5 | 5 | pass |
| C9 | `uv run pytest tests/test_project.py -k "template_type"` | 1 | 1 | pass |
| C10 | `uv run pytest tests/test_project.py -k "long_form_fields_and_template"` | 1 | 1 | pass |
| C11 | `uv run pytest tests/test_project.py -k "content_only_type"` | 1 | 1 | pass |
| C12 | `uv run pytest tests/test_project.py -k "fields_without_template"` | 1 | 1 | pass |
| C13 | `uv run pytest tests/test_project.py -k "unknown_type_option"` | 3 | 3 | pass |
| C14 | `uv run pytest tests/test_project.py -k "unknown_field_type"` | 4 | 4 | pass |
| C15 | `uv run pytest tests/test_project.py -k "option_value_rules"` | 5 | 5 | pass |
| C16 | `uv run pytest tests/test_types.py -k "direct_add_fix"` | 1 | 1 | pass |
| C17 | `uv run pytest tests/test_types.py -k "default_scope"` | 2 | 2 | pass |
| C18 | `uv run pytest tests/test_types.py -k "scope_not_allowed"` | 1 | 1 | pass |
| C19 | `uv run pytest tests/test_types.py -k "object_list_rule"` | 4 | 4 | pass |
| C20 | `uv run pytest tests/test_types.py -k "str_list_rule"` | 1 | 1 | pass |
| C21 | `uv run pytest tests/test_types.py -k "empty_required_values"` | 1 | 1 | pass |
| C22 | `uv run pytest tests/test_types.py -k "undeclared_field"` | 1 | 1 | pass |
| C23 | `uv run pytest tests/test_types.py -k "undeclared_type"` | 1 | 1 | pass |
| C24 | `uv run pytest tests/test_types.py -k "fact_text_add"` | 2 | 2 | pass |
| C25 | `uv run pytest tests/test_types.py -k "refused_add_no_embed_no_sql"` | 7 | 7 | pass |
| C26 | `uv run pytest tests/test_types.py -k "require_match"` | 1 | 1 | pass |
| C27 | `uv run pytest tests/test_types.py -k "require_absent_optional"` | 1 | 1 | pass |
| C28 | `uv run pytest tests/test_project.py -k "require_undeclared_field"` | 1 | 1 | pass |
| C37 | `uv run pytest tests/test_project.py -k "require_value_type"` | 5 | 5 | pass |
| C29 | `uv run pytest tests/test_types.py -k "keyed_machine_fact"` | 1 | 1 | pass |
| C30 | `uv run pytest tests/test_types.py -k "keyed_unknown_or_missing_key"` | 1 | 1 | pass |
| C31 | `uv run pytest tests/test_project.py -k "keyed_config_rules"` | 3 | 3 | pass |
| C32 | `uv run pytest tests/test_types.py -k "keyed_content_type"` | 1 | 1 | pass |
| C33 | `uv run pytest tests/test_types.py -k "check_fields_valid_no_side_effects"` | 1 | 1 | pass |
| C34 | `uv run pytest tests/test_types.py -k "check_fields_same_message"` | 3 | 3 | pass |
| C35 | `uv run pytest tests/test_types.py -k "check_fields_unscoped_and_scoped"` | 1 | 1 | pass |
| C36 | `uv run pytest tests/test_project.py -k "maintenance_example_shipped"` | 1 | 1 | pass |
| Build | `uv run ruff check src tests` | - | - | pass |
| Build | `uv run python -m compileall -q src` | - | - | pass |

## Mutations

| Mutation | Location | Killed |
| --- | --- | --- |
| C26 require match equality -> containment | `src/memhub_lite/schema.py:286` | yes |
| C17 default scope: only scope -> first listed scope | `src/memhub_lite/memory.py:182` | yes |
| C9 [...] section dropped when one field empty -> only when all empty | `src/memhub_lite/schema.py:313` | yes |
| C16 object item rendered in declared order -> reversed | `src/memhub_lite/schema.py:300` | yes |

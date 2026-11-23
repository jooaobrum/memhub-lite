# F15: Keyword-only memory - checks

Mutations: 7
Build: `uv run ruff check src tests examples`; `uv run python -m compileall -q src`
Plan: `.specs/features/keyword-only/plan.md`

10 checks in 1 slice · 2 one-way doors · 0 open

## Checks

**C1** - `Memory(db=, llm=)` (no embedder argument) starts; `add`, `propose`, `approve(fields=)` and `update` store only NULL vectors (AC 1)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_no_embedder_stores_null_vectors"`

**C2** - Keyword search: `E47 again?` → exactly the E47 row, `matched_by keyword`, `similarity None`; only stopwords → `[]`; `hybrid=True` the same; with `search.hybrid: false` in config the keyword leg still runs (AC 2)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_keyword_search or test_config_hybrid_false_still_keyword"`

**C3** - Two P-101 rows that both hold E47, searched with a P-101 filter, are both found (no common-keyword cut) (AC 2)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_common_keyword_kept_without_vectors"`

**C4** - `hybrid=False` with no embedder raises `hybrid=False searches by vector only, and this Memory has no embedder` with 0 checkouts (AC 2)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_hybrid_false_needs_an_embedder"`

**C5** - `widen=True` keyword-only: the P-101 fact in the subject tier, then a general E47 fact in the general tier (AC 2)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_widened_keyword_search"`

**C6** - The same text (case and spacing differ) → MERGE; a longer text → a new memory; a keyed `shift` slot → UPDATE (AC 3)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_same_text_merges_similar_text_does_not or test_keyed_slot_without_vectors"`

**C7** - A rejected fix proposed again (case differs) → `rejected:` drop; another action → PENDING (AC 3)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_rejected_repeat_by_text"`

**C8** - Backend on a keyword-only Memory: `write_file` P-101 → `saved #`, the same line on P-107 → `widened #…: also P-107`, `grep offset 0.3` → both pages, NULL vectors only (AC 4)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_deepagents_backend_without_embedder"`

**C9** - An embedder added later: the old NULL-vector row is a keyword hit with similarity None, the new row a vector hit, and the same text still merges into the old row (AC 5)
Proof: `uv run pytest tests/test_no_embedder.py -k "test_embedder_added_later"`

**C10** - The suites written with an embedder still pass unchanged (AC 1-5 do not change the vector path)
Proof: `uv run pytest tests/test_search.py tests/test_reconcile.py tests/test_subjects.py tests/test_propose.py`

## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| writes (5) | add C1 · propose C1 C7 · approve(fields) C1 · update C1 · write_page C8 | - |
| similarity users (5) | search C2-C5 · reconcile C6 · keyed slot C6 · rejected C7 · vector leg with NULL rows C9 | - |
| Landing doors (2) | 1 constructor C1 · 2 NULL vector C1 C9 | - |

## Handoff

- **Settled mid-build:** keyword-only search keeps common keywords (plan Assumptions)
- **Dispatched:** none - no independent verifier for this feature
- **Boundary:** C1-C10
- **Deviations:** none

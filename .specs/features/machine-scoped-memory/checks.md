# F4: Machine-scoped memory - checks

Mutations: 6
Build: `uv run ruff check src tests examples`; `uv run python -m compileall -q src`
Plan: `.specs/features/machine-scoped-memory/plan.md`

19 checks in 5 slices · 5 one-way doors · 0 open

## Checks

### S1 - A memory is bound to its machines and evidence

**C1** - `add(..., entities=[P-101, part 6205 role cause], evidence=[WO_9])` stores both as given and `get` returns them (AC 1)
Proof: `uv run pytest tests/test_subjects.py -k "entities_evidence_stored"`

**C2** - Entities `line` (undeclared), no `id`, a blank `id`, a bare string and an extra key each raise `ValidationError` naming the entity and listing `machine, model, part`, with 0 pool checkouts and 0 embed calls (AC 2)
Proof: `uv run pytest tests/test_subjects.py -k "entity_rule_refused"`

**C3** - Evidence as a string, without `id`, with a blank `kind`, or a list of strings raises `ValidationError` naming `evidence`, with 0 checkouts and 0 embed calls (AC 3)
Proof: `uv run pytest tests/test_subjects.py -k "evidence_rule_refused"`

### S2 - Different machines never merge

**C4** - The same text on P-101 then P-102 gives two `ADD` memories, in the same run and in another run (AC 4)
Proof: `uv run pytest tests/test_subjects.py -k "different_machines_stay_apart"`
Proof: `uv run pytest tests/test_reconcile.py -k "different_machines_never_compared"`

**C5** - Two writes differing only by a `part` (tag) entity merge into one memory (AC 5)
Proof: `uv run pytest tests/test_subjects.py -k "tag_entities_do_not_separate"`
Proof: `uv run pytest tests/test_reconcile.py -k "tag_entities_do_not_separate"`

**C6** - A memory with no isolated entity is a new memory next to the same text on P-101, and merges with the same text with no subject (AC 6)
Proof: `uv run pytest tests/test_subjects.py -k "no_subject_compared_with_no_subject"`

**C7** - The PRD fix on `[ABC123, ABC124]` is returned by a search filtered to either machine, and not by one filtered to `ABC125` (AC 7)
Proof: `uv run pytest tests/test_subjects.py -k "fix_on_two_machines_found_from_either"`

### S3 - Duplicates merge, evidence only

**C8** - Scenario 1 rows 1-2: WO_130's fix on `[ABC123]` in the same run is `MERGE` / `candidate` / version 2 into M1; evidence `WO_123, WO_124, WO_130` (WO_130 stored once when sent again); entities stay `[ABC123, ABC124]`; content, payload and status unchanged, v1 archived. A different text at similarity 0.95 merges keeping the stored content; same text with other case / spacing merges; similarity exactly 0.92 merges, 0.79 does not (AC 8)
Proof: `uv run pytest tests/test_subjects.py -k "duplicate_merges_evidence_only or duplicate_by_similarity_keeps_content"`
Proof: `uv run pytest tests/test_reconcile.py -k "same_text_and_duplicate_threshold or evidence_once"`

**C9** - M1 on `[ABC123]`, then the same fix on `[ABC123, ABC124]` in the same run: one memory, now on both machines (AC 9)
Proof: `uv run pytest tests/test_subjects.py -k "same_run_superset_adds_subjects"`
Proof: `uv run pytest tests/test_reconcile.py -k "overlap_only_in_one_run"`

**C10** - Scenario 1 row 7: the fix on `[ABC123]` in run `import-12-01` is a new `PENDING` memory next to M1 on `[ABC123, ABC124]` from `import-11-14` (AC 10)
Proof: `uv run pytest tests/test_subjects.py -k "different_run_overlap_not_compared"`

**C11** - At similarity 0.85 exactly one judge call is made: `same` → `MERGE`, `updates` → `UPDATE`, `unrelated` → `ADD`; an unreadable verdict or a failing judge → new memory; at 0.80 the judge is called, at 0.7999 and 0.79 it is not (AC 11)
Proof: `uv run pytest tests/test_subjects.py -k "judge_band or judge_not_called_below_band"`
Proof: `uv run pytest tests/test_reconcile.py -k "judge"`

**C12** - A judged `UPDATE` of an active user memory writes v2 `active` and archives v1; of an active workspace memory writes v2 `candidate`, v1 stays `active` and `get` still returns its content; of a pending candidate writes v2 `candidate` and archives v1 (AC 12)
Proof: `uv run pytest tests/test_subjects.py -k "update_routing or update_over_pending_candidate"`

### S4 - Keyed slots

**C13** - `seal` on P-101 and `seal` on P-102 are two memories; another key on the same machine is another slot (AC 13)
Proof: `uv run pytest tests/test_subjects.py -k "keyed_slots_per_machine"`
Proof: `uv run pytest tests/test_reconcile.py -k "keyed_slot"`

**C14** - Profile `shift`: the same value is `MERGE`; `day shift` from another run is `UPDATE` / `active` / v3 with v1, v2 archived, and no judge call (AC 14, scenario 3 row 7)
Proof: `uv run pytest tests/test_subjects.py -k "keyed_slot_merge_and_update"`

**C15** - Scenario 3 rows 6 and 8: after `update(M9, ...)`, an add of `expertise: pumps` is `CONFLICT` / `candidate` / v3 on M9; `get(M9)` still returns the person's v2; a `reviewer:` author conflicts too; the same value as the person's merges (AC 15, AD-019)
Proof: `uv run pytest tests/test_subjects.py -k "person_slot_conflict"`
Proof: `uv run pytest tests/test_reconcile.py -k "keyed_slot"`

**C16** - `update` writes `created_by == "user:tech-42"`; `add` keeps `tech-42` (AC 16, AD-020)
Proof: `uv run pytest tests/test_subjects.py -k "update_marks_person"`

### S5 - widen returns machine, model, then general

**C17** - `widen=True` on P-101 returns the P-101 fix and the P-101 model fact (`subject`), then the model-only fact on `grundfos-cr-32` (`broader`, though nearer than both), then the general fact (`general`), never the P-102 fact; `top_k=1` keeps the subject hit only (AC 17)
Proof: `uv run pytest tests/test_subjects.py -k "widen_tiers or widen_cut_at_top_k"`

**C18** - `widen=True` with no filters, with only `types`, with a top-level `AND`, or with `entities` next to a top-level `OR` raises `ValidationError` naming `widen`, with 0 checkouts and 0 embed calls (AC 18)
Proof: `uv run pytest tests/test_subjects.py -k "widen_rules"`

**C19** - Without `widen`, every hit has `tier is None` (AC 19)
Proof: `uv run pytest tests/test_subjects.py -k "no_widen_tier_none"`

## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (5) | 1 add signature C1 C2 C3 · 2 subject rule C4 C5 C6 C9 C10 · 3 MERGE C8 C9 · 4 Hit.tier / widen C17 C18 C19 · 5 events C8 C11 C12 C14 C15 | - |
| reconcile outcomes (4) | ADD C4 C10 C11 · MERGE C8 C11 C14 · UPDATE C11 C12 C14 · CONFLICT C15 | - |
| subject-rule branches (4) | equal sets C8 · overlap same run C8 C9 · overlap other run C10 · disjoint C4 | - |
| judge branches (5) | same · updates · unrelated · unreadable · below band - all C11 | - |
| UPDATE routing (3) | user active C12 C14 · workspace over active C12 · over a pending candidate C12 | - |
| slot authors (3) | add C14 · `user:` C15 · `reviewer:` C15 | - |
| widen tiers (3) | subject · broader · general - C17 | - |

## Swept

- validation: C2, C3, C18
- failure modes: C11 (judge fails or answers garbage → new memory)
- idempotency: C8 (the same evidence twice stored once; the same text twice is a MERGE, not a second memory)
- concurrency: n/a for reconcile in F4 - two writers of the same `version` are refused by `UNIQUE (memory_id, version)` and the second `add` raises (not retried; F3 `update` retries once, F3 C33)
- state transitions: C12, C14, C15 (which version stays active)
- authorization: n/a - review is F6
- observability: n/a

## Handoff

- **Settled mid-build:** two F1/F2 proofs changed by reconcile, kept to their intent: `test_unscoped_equals_scoped` now writes through two users, `test_require_match` expects `MERGE` for the second identical fix
- **Dispatched:** none - no independent Verifier sub-agent was started (not asked for); mutations were injected by the author's script
- **Boundary:** see `proofs.md`
- **Abandoned:** none

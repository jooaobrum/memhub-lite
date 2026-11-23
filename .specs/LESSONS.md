# LESSONS - auto-maintained by scripts/lessons.py

> Machine-owned. Do NOT hand-edit. Changes are overwritten on the next `lessons.py` write.
> Canonical state lives in `.specs/lessons.json`. Edit lessons only via the script.
> promote_threshold=2 distinct features · window_days=45 · quarantine_threshold=2

## Confirmed (load these at Plan/Checks)

Corroborated across multiple features. Safe to apply as guidance.

_none_

## Candidates (under observation - do NOT load as guidance yet)

Seen once or not yet corroborated. Tracked, not trusted.

### L-001 - A conditional index or DDL branch needs a test on each side of its bound (e.g. embedding_dim 2000 and 2001), not only the default size the fixtures use.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `store` · harmful: 0
- features: memory-on-postgres
- evidence: C3: store.py HNSW bound (store)
- last seen: 2026-11-14T17:52:33Z

### L-002 - Layered settings precedence needs a case where two layers set sibling keys under one nested parent; top-level overrides cannot catch a shallow merge.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `config` · harmful: 0
- features: memory-on-postgres
- evidence: C27: config.py _merge (config)
- last seen: 2026-11-14T17:52:33Z

### L-003 - Assert an error message by its phrase ("schema version 2"), never by a bare digit that random ids or prefixes in the same message can also contain.
- signal: `spec_precision_gap` · recurrence: 1 feature(s) · scope: `tests` · harmful: 0
- features: memory-on-postgres
- evidence: C12/C13 test_store.py (tests)
- last seen: 2026-11-14T17:52:33Z

### L-004 - A rule with an 'else' branch (only scope, else user) needs an example on every branch, including the multi-member case that reaches the else.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `schema` · harmful: 0
- features: project-defined-memory
- evidence: AC 17 (schema)
- last seen: 2026-11-14T18:34:48Z

### L-005 - A config value compared later to user data (require:) must be type-checked against its field at load, because YAML turns 123 and yes into int and bool.
- signal: `ac_gap` · recurrence: 1 feature(s) · scope: `config` · harmful: 0
- features: project-defined-memory
- evidence: AC 37 (config)
- last seen: 2026-11-14T18:34:48Z

### L-006 - When a criterion names a position in an error (steps.0.action), every example of that criterion asserts the full path, not only the field.
- signal: `spec_precision_gap` · recurrence: 1 feature(s) · scope: `tests` · harmful: 0
- features: project-defined-memory
- evidence: tests/test_types.py:79 (tests)
- last seen: 2026-11-14T18:34:48Z

### L-007 - A text match the criterion calls case- and spacing-insensitive needs an example that differs in case and spacing, not one copied exactly.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `extract` · harmful: 0
- features: line-check
- evidence: extract.py _cite (extract)
- last seen: 2026-11-23T11:48:19Z

### L-008 - A prompt criterion that names content per item asserts that content for every item, not only a heading per item.
- signal: `spec_precision_gap` · recurrence: 1 feature(s) · scope: `tests` · harmful: 0
- features: line-check
- evidence: test_line_check.py test_one_call_and_prompt (tests)
- last seen: 2026-11-23T11:48:20Z

### L-009 - An id shortened against its neighbours must be computed only over the rows that display it, or an unrelated row changes it.
- signal: `ac_gap` · recurrence: 1 feature(s) · scope: `pages` · harmful: 0
- features: page-view
- evidence: pages.py build_page short_ids (pages)
- last seen: 2026-11-23T11:48:20Z

### L-010 - An order declared by a config file needs fixture names whose declared order differs from their alphabetical order.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `pages` · harmful: 0
- features: page-view
- evidence: pages.py _readme order (pages)
- last seen: 2026-11-23T11:48:20Z

### L-011 - Every tie-break in a sort key needs rows that tie on all earlier keys.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `pages` · harmful: 0
- features: page-view
- evidence: pages.py _order (pages)
- last seen: 2026-11-23T11:48:20Z

### L-012 - A rule with a branch per page kind needs a test on each kind, the catch-all page included.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `pages` · harmful: 0
- features: page-view
- evidence: pages.py waiting general (pages)
- last seen: 2026-11-23T11:48:20Z

### L-013 - A normalisation applied to one entity kind needs an assertion that the other kinds stay as given.
- signal: `surviving_mutant` · recurrence: 1 feature(s) · scope: `filters` · harmful: 0
- features: page-view
- evidence: filters.py _entity (filters)
- last seen: 2026-11-23T11:48:20Z

### L-014 - When ids are normalised on write, the plan must say which read operators normalise too; partial matches are the easy one to miss.
- signal: `spec_precision_gap` · recurrence: 1 feature(s) · scope: `filters` · harmful: 0
- features: page-view
- evidence: filters.py prefix/contains (filters)
- last seen: 2026-11-23T11:48:20Z

### L-015 - A criterion with 'not empty and not X' needs an example of the empty value as well as X.
- signal: `spec_precision_gap` · recurrence: 1 feature(s) · scope: `tests` · harmful: 0
- features: page-view
- evidence: test_pages.py tags_by_provenance (tests)
- last seen: 2026-11-23T11:48:20Z

## Quarantined (failed when applied - ignore)

A confirmed lesson that recurred alongside failure. Kept for the maintainer to review.

_none_

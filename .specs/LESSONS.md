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

## Quarantined (failed when applied - ignore)

A confirmed lesson that recurred alongside failure. Kept for the maintainer to review.

_none_

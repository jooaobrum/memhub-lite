# Project state

## Decisions

| ID | Decision | Rationale | Status | Date |
| --- | --- | --- | --- | --- |
| AD-001 | The import name is `memhub_lite` (distribution `memhub-lite`): `from memhub_lite import Memory` | asked (F1): "`memhub_lite`, or `memhub` under a different distribution name?" - user chose "memhub_lite (Recommended)"; installs beside full memhub, matches the PRD samples and tree | active | 2026-11-14 |
| AD-002 | Every write returns `WriteResult(events=[Event], dropped=[Dropped])`; `Event` = `id` (stable memory id), `version`, `event`, `status`, `type`, `scope`, `content`; no embedding anywhere in a result. `add("text")` gives one event | asked (F1): "Which shape should every write return?" - user chose "events + dropped (Recommended)" over a flat single-write result; one shape for direct and `infer=True` writes | active | 2026-11-14 |
| AD-003 | `Memory(config=<dict>)` is the code layer: `./memhub.yaml` (or the dict's `config_file:`) and `MEMHUB_*` env still load beneath it; order defaults < yaml < env < code | asked (F1): "When `config` is a dict, should `./memhub.yaml` still be read underneath it?" - user chose "Dict overrides the yaml (Recommended)" | active | 2026-11-14 |
| AD-004 | A plain-text `add("text")` is stored as type `fact` with fields `{content: text}`; from F2 on, it needs the project's memory.md to declare `fact`, else `ValidationError` naming `type=` | asked (F1): "What type should a plain text add get?" - user chose "Built-in `fact` (Recommended)" over a permanent package type | active | 2026-11-14 |
| AD-005 | `Memory(...)` creates its tables at construction (`IF NOT EXISTS`, schema version row); there is no `init()` / `migrate()`. Departs from full memhub's AD-002 (explicit `m.init()`) | issue #1 "Done when": "`Memory(db=pool, llm=, embedder=)` creates its tables `IF NOT EXISTS`"; PRD D8 | active | 2026-11-14 |

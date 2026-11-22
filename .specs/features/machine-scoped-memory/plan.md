# F4: Machine-scoped memory

**Approved**: 2026-11-22 - auto-mode: user: "Take the Issues 3, 4 and 5. Use the tlc spec lean w/ auto-mode. Plan first, and implement." Decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

After F3, every `add` writes a new memory. The same work-order fix imported twice becomes two
memories, so a lead reviews it twice and a search returns it twice. Nothing ties a memory to a
machine: `entities` exists as a column but no write sets it, so "what fixed P-101" cannot be told
from "what fixed P-102", and a fix confirmed on ABC123 and ABC124 cannot be found from either.
A keyed fact such as `seal` can be written twice for one machine with two values, and a person's
correction can be overwritten by the next import. The evidence is issue #4, PRD L9 and L13 (`widen`),
the reconcile paragraph of the pipeline, and Simulation scenario 1 (rows 1, 2, 3, 7), scenario 3
(rows 6, 7, 8) and gaps S1 #2, S2 C7, S3 #3.

When this ships, `add(..., entities=[...], evidence=[...])` binds a memory to its subjects and its
work orders. Each write is reconciled before it is stored: a duplicate on the same machine set merges
its evidence into the memory it repeats, a keyed slot is updated or raises a CONFLICT, and a person's
edit is never overwritten. Memories on different machines never merge, except overlapping machine sets
within one `run_id`. `search(..., widen=True)` returns the machine's memories, then its model's, then
general ones.

## Shape

This ports full memhub's `reconcile._subjects` / `_same_subjects`, the slot rule and the judge call,
cut down to two settings (`duplicate`, `judge_band`). It drops terms, areas in reconcile, `extends`,
stale rows, `assertion` and `verified`. Every rule that changes an outcome runs in `reconcile.py`
(subjects, slots, duplicates, judge verdict, the version to write) or `search.py` (tiers). pytest
reaches `reconcile.decide` with plain rows and no database, and the rest through `Memory` on the real
Postgres fixture with `FakeEmbeddings` and `FakeChatModel`.

1. app -> `Memory.add(data, type, scope, entities, evidence)` (exists, `memory.py`) - checks ids, the
   fields (`schema.check`), `entities` against memory.md's entity types and `evidence` (a list of
   mappings), before any SQL or model call
2. `Memory` - `embed_query(content)` once, then opens one transaction
3. `Store.peers` (new) - the newest version of every memory of the same workspace, type and scope (and
   user, for user scope) whose newest status is `active` or `candidate`, nearest first, with its
   similarity
4. `reconcile.decide` (new, `reconcile.py`) - keeps the peers about the same isolated subjects (or an
   overlapping set in the same `run_id`), then: keyed slot -> MERGE / UPDATE / CONFLICT; same text or
   similarity >= `duplicate` -> MERGE; inside `judge_band` -> one `judge` call; else ADD. Out: a
   `Decision` (action, target, the row to write)
5. `Store.write` (new) - inserts the new version and, for an UPDATE that replaces it, archives the
   version it replaces, in the same transaction. `UNIQUE (memory_id, version)` refuses a second writer
6. `Memory` -> app: `WriteResult` with one `Event` (ADD, MERGE, UPDATE, PENDING or CONFLICT)
7. app -> `search(..., widen=True, filters={"entities": [...]})` -> `search.tiers` (new): subject,
   broader, general, each a full hybrid search (F3) with its own `top_k`; hits concatenated in tier
   order, each with `tier`

```mermaid
sequenceDiagram
    participant App
    participant M as Memory (memory.py)
    participant R as reconcile.py
    participant J as judge (chat model)
    participant St as Store (store.py)
    App->>M: 1. add(fields, type, entities, evidence)
    M->>M: 1. check ids, fields, entities, evidence (no SQL)
    M->>M: 2. embed_query(content) once
    M->>St: 3. peers(workspace, type, scope, owner, vector)
    St-->>M: 3. newest versions, nearest first
    M->>R: 4. decide(new, peers)
    R->>J: 4. one call, only inside judge_band
    R-->>M: 4. Decision (ADD / MERGE / UPDATE / CONFLICT)
    M->>St: 5. write version, archive replaced (one transaction)
    M-->>App: 6. WriteResult
    App->>M: 7. search(query, widen=True, filters entities)
    M->>St: 7. subject tier, broader tier, general tier
    M-->>App: 7. hits in tier order, each with tier
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | `add` always inserted version 1 of a new memory. It now reconciles: it may write version n+1 of an existing memory (MERGE, UPDATE, CONFLICT) |
| domain | A memory had at most one live version. A workspace UPDATE or a CONFLICT now writes a `candidate` version above the `active` one, which stays active until F6 approves the change (AD-018, AD-019) |
| domain | `update()` wrote `created_by = user_id` (F3). It now writes `"user:<user_id>"`, which marks a person's edit (AD-020) |
| stored data | nothing to migrate, `SCHEMA_VERSION` stays 1. `entities` and `evidence` are now written by `add` |
| readers | `get_all` lists a memory under the status of its active version, else its newest (so a pending change above an active version does not hide it). F5 extraction calls the same reconcile. F6 approves pending changes |

```mermaid
stateDiagram-v2
    [*] --> new : add
    new --> ADD : no peer about the same subjects
    new --> MERGE : same text, similarity >= duplicate, or judge "same"
    new --> UPDATE : keyed slot new value, or judge "updates"
    new --> CONFLICT : keyed slot set by a person
    MERGE --> [*] : version n+1, evidence added, status kept
    UPDATE --> [*] : user scope n+1 active, n archived; workspace n+1 candidate
    CONFLICT --> [*] : n+1 candidate, n stays active
```

## Surface

None - no HTTP route. The Python changes (`add(entities=, evidence=)`, `search(widen=)`, `Hit.tier`,
`MERGE` / `CONFLICT` events) are consumed outside, so they are pinned as Landing doors.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. `add` signature | `add(data, *, type=None, scope=None, entities=None, evidence=None)` (plus the ids on `Memory`). `entities`: a list of `{"type": str, "id": str}` with an optional `"role": str`; `type` declared in memory.md. `evidence`: a list of mappings, each with a non-empty text `kind` and `id` (e.g. `{"kind": "work_order", "id": "WO_123"}`) | `entities=` as `{"machine": ["P-101"]}`: a second shape next to the filter grammar's `{"type", "id"}` |
| 2. Subject rule (AD-016) | two memories are compared only when the sets of their isolated `(type, id)` are equal, or overlap and both versions carry the same `run_id`. Tag entities never separate memories | comparing every memory of the type: P-101 and P-102 knowledge would merge (L9) |
| 3. MERGE (AD-017) | version n+1 of the target: its content, payload, embedding, type and status unchanged; evidence = target's + new entries not already there (same `kind` and `id`); entities = target's, plus the new memory's isolated subjects when they are not a subset (same run only) | ADD when a machine is added (issue #4 settle-here, replaced by its "Rule change: one memory, many machines") |
| 4. `Hit.tier` and `widen` | `Hit.tier: Literal["subject", "broader", "general"] \| None`, `None` when `widen` is false. `widen=True` needs a top-level `entities` in `filters` and no `AND` / `OR` / `NOT` at the top level, else `ValidationError` | a numeric tier: callers would have to know the order to read it |
| 5. Events | `ADD` (new memory, user scope), `PENDING` (new memory, workspace scope), `MERGE`, `UPDATE`, `CONFLICT`. `Event.status` is the status of the version written | one `PENDING` for every candidate: a reviewer could not tell a new memory from a change |

- Nothing else in this change is hard to reverse

## Criteria

### S1: A memory is bound to its machines and evidence (P0)

**Acceptance Criteria**

1. WHEN `add` is given `entities` and `evidence` THEN the stored version SHALL hold them as given (entities in order, `role` kept) and `get` SHALL return them
2. IF an entity is not a mapping of text `type` and `id` (optional text `role`), or its `type` is not declared in memory.md, THEN `add` SHALL raise `ValidationError` naming it and listing the declared types, before any SQL or model call
   - `{"type": "line", "id": "L2"}` → lists `machine, model, part`; `{"type": "machine"}` → error; `{"type": "machine", "id": ""}` → error; `entities="P-101"` → error
3. IF `evidence` is not a list of mappings each with non-empty text `kind` and `id` THEN `add` SHALL raise `ValidationError` naming `evidence`, before any SQL or model call

### S2: Different machines never merge (P0)

4. WHEN the same text is added on `P-101` and then on `P-102`, in the same run or not, THEN there SHALL be two memories, each with its own machine
5. WHEN two memories differ only by a `tag` entity (`part`) THEN they SHALL be compared as one subject set (a duplicate merges)
6. WHEN a memory has no isolated entity THEN it SHALL be compared only with memories that have none
7. WHEN the PRD fix is added on `[ABC123, ABC124]` THEN a search filtered to `ABC123` and one filtered to `ABC124` SHALL each return it (scenario 1, row 1)

### S3: Duplicates merge, evidence only (P0)

8. WHEN a write has the same text (whitespace and case ignored) as a peer, or a similarity ≥ `reconcile.duplicate`, THEN it SHALL be a `MERGE` into the nearest such peer: version n+1 with the same content, payload and status, and the new evidence appended once (AD-017)
   - scenario 1 rows 1-2: WO_130's fix on `[ABC123]` in run `import-11-14` merges into M1 on `[ABC123, ABC124]`: `MERGE` / `candidate` / version 2; evidence `WO_123, WO_124, WO_130`; entities stay `[ABC123, ABC124]`
   - the same evidence sent twice is stored once
9. WHEN a same-run write is about a superset of the peer's isolated subjects THEN the MERGE SHALL add the missing subjects to the memory (one memory, many machines)
   - M1 on `[ABC123]`, then the same fix on `[ABC123, ABC124]` in the same run → one memory on both machines
10. WHEN the overlapping sets come from different `run_id`s THEN the write SHALL NOT be compared, and becomes a new memory (scenario 1, row 7)
11. WHEN the nearest peer's similarity is inside `judge_band` (≥ low, < `duplicate`) THEN exactly one `judge` call SHALL be made, and its verdict `same` → `MERGE`, `updates` → `UPDATE`, `unrelated` or unreadable → a new memory; below the band no judge call SHALL be made
12. WHEN the target is `active` and user scope THEN an `UPDATE` SHALL write version n+1 `active` and archive version n; WHEN the target is workspace scope THEN it SHALL write n+1 `candidate`, and an active n SHALL stay active (AD-018)

### S4: Keyed slots (P0)

13. WHEN a keyed write finds no peer with the same `key` and subjects THEN it SHALL be a new memory; the same `key` on another machine SHALL be another slot
    - `seal` on P-101 and `seal` on P-102 → two memories
14. WHEN the slot holds the same content THEN `MERGE`; WHEN it holds another value written by `add` THEN `UPDATE` (scenario 3 row 7: profile `shift` night → day, user scope: v2 `active`, v1 `archived`), with no judge call
15. WHEN the slot's newest version was written by a person (`update()`, `created_by` starting `user:` or `reviewer:`) THEN a different value SHALL be a `CONFLICT`: version n+1 `candidate` holding the proposed content, and version n SHALL stay `active` and unchanged (AD-019)
    - scenario 3 rows 6 and 8: `update(M9, expertise ...)` then an add of `expertise: pumps` → `CONFLICT`, `get(M9)` still returns the person's value
16. WHEN `update(id, fields)` writes a version THEN its `created_by` SHALL be `"user:<user_id>"` (AD-020)

### S5: widen returns machine, model, then general (P0)

17. WHEN `search(query, widen=True, filters={"entities": [{"type": "machine", "id": "P-101"}]})` runs THEN hits SHALL come in tier order: memories on P-101 (`tier == "subject"`), then memories on the other isolated subjects that P-101's visible active memories carry and not on P-101 (its model, `"broader"`), then memories with no isolated entity (`"general"`); each tier searched with its own `top_k`, the whole cut at `top_k`
    - P-101 fix, P-101 `machine_fact model` naming model `grundfos-cr-32`, a model-only fact on `grundfos-cr-32`, a general fact, a P-102 fact → order subject, subject, broader, general; P-102 absent
18. IF `widen=True` has no top-level `entities` filter, or has `AND` / `OR` / `NOT` at the top level, THEN `ValidationError` before any SQL or model call
19. WHEN `widen` is false THEN every hit's `tier` SHALL be `None` and F3 behaviour SHALL be unchanged

## Out of scope

| Excluded | Why |
| --- | --- |
| `add(messages, infer=True)`, `entities=` as a default for extracted candidates | F5 (it calls this reconcile) |
| Review rule per type, approve / reject of a pending change or a CONFLICT, `reviewed_by: "auto"` | F6 (L11, L12). F4 keeps F1 routing: user scope active, workspace scope candidate |
| Amending a pending candidate instead of a conflict (L17) | F6 |
| `require_filter` guard on search | not in issue #4 "Done when"; parsed since F2 |
| Removing a machine from a memory, archiving when no subject is left | #12 page write-back |
| Areas in reconcile, `extends`, stale rows | lean cuts (two reconcile settings only) |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Direct adds are reconciled | yes, same rules as extraction | Simulation scenario 1 rows 2 and 7 reconcile `infer=False` imports | n |
| Peers | newest version of each memory, status `active` or `candidate` | scenario 1 row 2 merges into a pending M1 | n |
| Machine set on a same-run merge | union when the new set adds machines | issue #4 "Rule change: one memory, many machines" replaces "ADD when a machine is added" | n |
| Workspace UPDATE / CONFLICT | a `candidate` version above the active one | issue #4 settle-here "a content change is an UPDATE"; Simulation gap S3 #3 "goes back to candidate"; no `conflicts_with` column, so no migration | n |
| Who is "a person" | `created_by` starting `user:` (F4 `update`) or `reviewer:` (F6) | Simulation S3 #6 `created_by=user:tech-42`, S1 M1 `reviewer:lead-03` | n |
| Judge verdicts | `same`, `updates`, `unrelated`; unreadable → new memory | PRD "one judge call (ADD, UPDATE or keep)"; a wrong merge is worse than a duplicate the reviewer sees | n |
| Broader subjects | the other isolated entities carried by the subject's visible active memories | PRD "machine, then its model"; Simulation S2 C3 keeps `model` beside P-101 | n |
| Evidence identity | same `kind` and `id` | work orders and traces have stable ids | n |

**Open questions:** none - all resolved or logged above.

## Sources

- [Issue #4 F4: Machine-scoped memory](https://github.com/jooaobrum/memhub-lite/issues/4) - binding - "Done when", lean rule (two reconcile settings), settle-here and the rule change
- [memhub-lite PRD / TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH) (read 2026-11-22) - binding - L9, L13, pipeline Reconcile, Direct add from work orders, Simulation scenarios 1 and 3 and gaps
- full memhub `main` (`pipeline/reconcile.py`, `service.py` `_subject_tiers`) - non-binding - code to cut down
- `.specs/STATE.md` AD-006, AD-008, AD-011 to AD-015 - binding

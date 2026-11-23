# F6: Review

**Approved**: 2026-11-23 - user: "go ahead" after the plan listed its open questions with recommended answers; every recommended answer is taken. Other decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

After F5, memhub-lite routes every write one way: user scope is active, workspace scope waits as a
`candidate`. Nothing ever leaves `candidate`. A lead cannot see what waits, approve it (as is or edited),
reject it, or let a personal note become team knowledge. `memory.md`'s `review:` and the project's
`review: none | workspace | all` are loaded (F2) but never read, so a `machine_fact` declared
`review: false` still waits and a `qualification` declared `review: true` in user scope is active at once.
A CONFLICT on a user's own profile slot (Simulation S3 #8) has no reviewer at all.

The deepagents MVP (#10 → #6 → #11 → #12 → #13) also needs from this feature: a `flag` status for a line
nobody said, edit and archive proposals as candidate versions of the same memory, and rejected rows that
stay findable so #12 can refuse a close repeat. The evidence is issue #6 (with its scope change), PRD
L11, L12, L17, Public API, and Simulation scenario 3 steps 1-2 and 6-8.

When this ships, every write is routed by one review rule; `queue()`, `approve(id, fields=)`,
`reject(id)` and `promote(id)` work on `Memory` and `ScopedMemory`; and `examples/maintenance/review.py`
runs the lead's loop.

## Shape

This adds the review half of full memhub's `MemoryService` (queue, approve, reject, promote) into
`memory.py`, one rule function `needs_review(spec, scope, settings)`, schema version 2 in `store.py`
(`reviewed_by`, status `flag`) and a store query for rejected rows. No new module (N3: 10 modules).
Who-may-review and the routing rule are pure functions reached by pytest with plain data; the rest is
reached through `Memory` on the real Postgres fixture.

1. app -> `Memory.add` / `update` / (F7, #12) `propose` (exists) - every write goes through `_write`
2. `_write` (changes) - reconcile decides (F4); the review rule picks the status:
   `conflict` → `candidate`; else `needs_review(type, scope)` → `candidate`, else `active` with `reviewed_by = "auto"`
3. reviewer -> `queue()` (new) - the candidates and flags this caller may review, oldest first
4. reviewer -> `approve(id, fields=None)` (new) - in one transaction: check (and edit) the pending version,
   make it active, archive what it supersedes, or archive the memory for an archive proposal
5. reviewer -> `reject(id)` (new) - the pending version becomes `rejected` (a flag is dismissed: `archived`)
6. owner -> `promote(id)` (new) - their user memory written again as a workspace memory through `_write`

```mermaid
sequenceDiagram
    participant App as App / agent
    participant M as Memory (memory.py)
    participant R as reconcile.py
    participant S as Store (Postgres)
    participant Lead as Reviewer
    App->>M: 1. add / update / promote
    M->>R: 2. decide (ADD, MERGE, UPDATE, CONFLICT)
    M->>M: 2. needs_review(type, scope) / conflict waits
    M->>S: 2. write active (reviewed_by auto) or candidate
    Lead->>M: 3. queue()
    M->>S: 3. candidates + flags the caller may review
    Lead->>M: 4. approve(id, fields=) / 5. reject(id)
    M->>S: 4-5. one transaction: activate + archive superseded, or reject
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | F1 routing ("user active, workspace candidate") becomes the review rule (L11). With the default `review: workspace` and no type `review`, outcomes are unchanged |
| domain | AD-018: a workspace UPDATE over an active memory waits **only when the rule says review**; a `review: false` type updates in place (n+1 active, n archived) |
| domain | L17: a CONFLICT target that is a `candidate` is amended (UPDATE, n archived), never a CONFLICT. Only an `active` slot set by a person raises CONFLICT |
| domain | `update()` by the owner of a user memory whose type has `review: true` writes an edit proposal (n+1 `candidate`), not an active version |
| stored data | schema version 2: `reviewed_by text` (NULL on older rows), status `flag` added to the status CHECK. Upgrade in place from version 1 |
| stored data | reconcile peers: the newest **active or candidate** version of each memory, not the newest version (a rejected n+1 must not hide an active n) |
| API | `Record.reviewed_by: str \| None`; `Record.status` and `Event.status` gain `flag`; `get_all(status="flag")` accepted |
| readers | #11 page tags (`[reviewed]` = `reviewed_by` is a person) and `## Pending review`; #12 rejected-repeat refusal and archive / edit proposals; #13 S3-S7, S11, S12 |

## Surface

None - no HTTP route. The method signatures, the review rule values and the stored `reviewed_by` / `flag`
shapes are consumed outside, so they are pinned as Landing doors.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Review rule | `needs_review = type.review if type.review is not None else {"none": False, "workspace": scope == "workspace", "all": True}[settings.review]`; CONFLICT always waits | the type's `review` only counting for workspace scope: #13 S12 needs a user-scope type that waits |
| 2. `reviewed_by` | `"auto"` when the rule let the row in; the reviewer's `user_id` on approve (and on an approver's `update` of a workspace memory); `NULL` on a candidate, a flag and pre-v2 rows. `created_by` of an approve with `fields` is `"reviewer:<user_id>"` | a boolean `reviewed`: #11 must tell a person from the rule |
| 3. Methods | `queue() -> list[Record]`; `approve(id, fields=None) -> Record` (the version now in force, or the archived one for an archive proposal); `reject(id) -> Record`; `promote(id) -> WriteResult`. Same on `ScopedMemory` | approve / reject returning `WriteResult`: needs new `Event.event` values (`APPROVE`, `REJECT`) that L5 does not list |
| 4. Statuses | `active, candidate, archived, rejected, flag`; a dismissed flag is `archived`, a rejected candidate `rejected` | a dismissed flag as `rejected`: #12 refuses a line close to a rejected row, so a dismissed flag would block a true later line |
| 5. Proposals | an edit proposal is candidate version n+1 of the same `memory_id` above the active n; an archive proposal is a candidate n+1 with `payload["_action"] == "archive"` (content and fields of n) | a separate proposals table: one more table and migration for the same row shape |
| 6. Schema v2 | `ALTER TABLE {p}_memory ADD COLUMN IF NOT EXISTS reviewed_by text`; the status CHECK is dropped by its name looked up in `pg_constraint` and re-added with `flag`; version row → 2 | a fresh table: existing tables carry data |

- Nothing else in this change is hard to reverse

## Criteria

### S1: One review rule for every write (P0)

1. WHEN a memory is written THEN its status SHALL follow door 1: active (with `reviewed_by = "auto"`) when no review is needed, else `candidate` (`reviewed_by` NULL), for ADD and UPDATE; MERGE keeps the target's status (AD-017)
   - project `review: workspace`: `fix` (`review: true`) → candidate; `machine_fact` with `review: false` → active `auto`; `profile` (user, `review: false`) → active `auto`; `qualification` (user, `review: true`) → candidate (strong case: user scope that waits)
   - project `review: none`, a workspace type with no `review` → active `auto`; project `review: all`, a user type with no `review` → candidate
2. A CONFLICT SHALL always be `candidate`, whatever the rule says (L11)
3. WHEN reconcile's target is a `candidate` THEN an UPDATE or a would-be CONFLICT SHALL amend it: version n+1 routed by the rule (AC 1), n `archived`, event `UPDATE` (L17)
   - a keyed `profile` (`review: false`) slot whose newest version is a candidate written by `user:tech-42`, then a new value → `UPDATE` active v2, v1 archived; not `CONFLICT`
4. WHEN a workspace UPDATE over an active memory needs no review THEN n+1 SHALL be active and n archived; WHEN it needs review THEN n stays active under an n+1 candidate (AD-018 unchanged)
5. Reconcile SHALL compare against each memory's newest active or candidate version, so a rejected n+1 above an active n still lets a duplicate MERGE into n

### S2: queue (P0)

6. `queue()` SHALL return, oldest `created_at` first, every pending version (status `candidate` or `flag`) the caller may review (door 3, AC 13): workspace ones and other users' user-scope ones whose type has `review: true` when the caller has the approver role; and the caller's own user-scope candidates whose type does not have `review: true`, conflicts included (Simulation gap S3 #8)
   - tech-42 without the role sees their profile CONFLICT and not the plant's fix candidates; lead-03 with the role sees the fix candidates and anna's `qualification` candidate, and not tech-42's profile conflict
7. Archived, rejected and active rows SHALL never be queued

### S3: approve (P0)

8. WHEN `approve(id)` runs on a memory whose newest pending version is a candidate THEN, in one transaction, that version SHALL become `active` with `reviewed_by = <reviewer>`, and the memory's previously active version (if any) `archived`; no new version, no embed call
   - Simulation S3 #1: `approve(M5)` → M5 v2 active, `get(M5).version == 2`
9. WHEN `approve(id, fields=...)` runs THEN the fields SHALL be merged over the candidate's payload, checked like any write (`schema.check`, `require:`), re-rendered and re-embedded, and written as version n+1 `active`, `created_by = "reviewer:<uid>"`; the candidate n SHALL stay in `history` as `archived` with its proposed text
   - Simulation S1 #6: `approve(M1, fields={"steps": [..., {"cause": "BBBBBB", "action": "9DSIQJDIJ, torque 45 Nm"}]})` → M1 v3 active, content ends `torque 45 Nm`, v2 archived with the old text
   - `fields` that fail `require:` → `ValidationError`, nothing changes (strong case: the candidate stays pending)
10. IF `fields` changes a keyed type's `key` THEN `ValidationError` naming the key, nothing changes (L12, AD-015)
11. WHEN the pending version is an archive proposal THEN `approve` SHALL archive the active version and the proposal (no active version left); IF `fields` is given THEN `ValidationError` ("an archive proposal takes no fields")
12. IF the pending version is a `flag` THEN `ValidationError("a flag is not a memory: reject it to dismiss it")`; IF the memory has no pending version THEN `NotFound`
13. A caller may approve or reject when: the approver role is in `roles`, for workspace memories and user-scope memories whose type has `review: true`; or the caller is the owner of a user-scope candidate whose type does not have `review: true`. Otherwise `Forbidden` naming the role (AD-012)
    - owner approving their own `qualification` candidate → `Forbidden`; owner approving their profile CONFLICT → active, previous v archived (Simulation S3 #8 resolved by the user)
14. Two `approve` calls racing on the same candidate SHALL leave exactly one active version (the second gets `NotFound`)

### S4: reject (P0)

15. WHEN `reject(id)` runs on a pending candidate THEN it SHALL become `rejected` in place; an active version below it SHALL stay active
    - Simulation S3 #2: `reject(M10)` → `get(M10)` is `NotFound`, `history(M10)[-1].status == "rejected"`, absent from `search`
16. WHEN `reject(id)` runs on a `flag` THEN it SHALL become `archived` (dismissed), so it is never returned as rejected (door 4)
17. A rejected row SHALL stay findable: `Store.rejected(workspace_id, type, scope, owner, vector)` returns the rejected versions nearest first with `similarity` (consumed by F7 / #12)

### S5: promote (P1)

18. WHEN the owner calls `promote(id)` on their active user memory THEN its active payload, entities, areas and evidence (plus `{"kind": "memory", "id": <user memory id>}`) SHALL be written as a workspace memory through `_write` (reconciled, routed by S1), and the user memory SHALL stay unchanged
    - a `note` (scopes user, workspace) promoted → `PENDING` workspace candidate; the same text promoted twice → `MERGE`
19. IF the type does not allow workspace scope THEN `ValidationError`; IF the memory is not the caller's active user memory THEN `NotFound`

### S6: update and the rule (P1)

20. WHEN the owner `update`s a user memory whose type has `review: true` THEN version n+1 SHALL be a `candidate` (edit proposal) and n stay active; other owner updates stay active with `reviewed_by = "auto"`; an approver's update of a workspace memory SHALL be active with `reviewed_by = <uid>` (AD-011 unchanged otherwise)

### S7: Schema version 2 (P0)

21. WHEN `Memory(...)` opens tables at schema version 1 THEN it SHALL upgrade them to version 2 in one transaction: the rows stay, `reviewed_by` is NULL on them, and a `flag` row can be written; a version 3 table is refused (F1 AC unchanged)
22. `get_all(status="flag")` SHALL list flags; `search` SHALL never return a flag or a candidate

### S8: Scenario 3 and example (P0)

23. Simulation scenario 3 steps 1-2 and 6-8 with direct adds and fake models SHALL give the table's results: M5, M6, M7 active and M10 rejected (steps 1-2); M9 v2 `UPDATE` active `created_by = user:tech-42` (6); M8 v2 `UPDATE` active, v1 archived (7); `profile.expertise` → `CONFLICT` candidate, M9 v2 still active and in tech-42's `queue()` (8)
24. The repository SHALL contain `examples/maintenance/review.py` with `run(mem)`: list `queue()`, approve one with `fields=`, reject one; run with fake models on the test database it SHALL return the approved record and the rejected one without error

## Out of scope

| Excluded | Why |
| --- | --- |
| `propose(...)` and the rejected-repeat refusal | F7 / #12: F6 only keeps rejected rows findable (AC 17) |
| Writing flags, edit and archive proposals from a page | #12 `write_page`; F6 approves and rejects them, tests seed them with `tests/seed.py` |
| A review UI, notifications, reviewer assignment | host app |
| `queue()` filters (type, subject) and paging | lean rule: a lead's queue is small; add when asked |
| `reviewed_at` column | `created_at` of the approved version is enough for a plain approve; history shows the order |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Plain approve | flips the candidate to active in place, no new version | Simulation S3 #1 keeps "M5 v2" after approve; S1 #6 adds v3 only with `fields` | n |
| Who reviews a user-scope type with `review: true` | the approver, who then sees that user's candidate in `queue()` | "owner unless its type requires review" leaves no one else; #13 S12 | n |
| "Type requires review" | the type's own `review: true`; the project `review: all` alone does not take the owner's right away | L12 wording names the type | n |
| Promote | a new workspace memory, the user memory kept, evidence links back | the two scopes have different visibility; one `memory_id` across scopes would leak through `history` | n |
| A dismissed flag | `archived` | issue #6: "never blocks a later line" | n |
| Amend | a would-be CONFLICT over a candidate is an UPDATE | L17 | n |
| Owner update of a `review: true` user type | edit proposal (candidate n+1) | otherwise `update` would bypass the review the type asks for | n |
| Schema versions | F6 → 2, F8 → 3 (F8 lands after F6) | no shared migration step between parallel branches | n |

**Open questions** (one-way doors, recommended answer first):
- Door 3: `approve` / `reject` return a `Record` (recommended) or a `WriteResult` with new `APPROVE` / `REJECT` events?
- Door 1: does a type's `review:` also govern user scope (recommended, #13 S12), or only workspace scope?

## Sources

- [Issue #6 F6: Review](https://github.com/jooaobrum/memhub-lite/issues/6) - binding - "Done when", settle-here, scope-change additions (flag, edit / archive proposals, rejected rows findable)
- [Issue #12](https://github.com/jooaobrum/memhub-lite/issues/12), [#13](https://github.com/jooaobrum/memhub-lite/issues/13) - binding for what they read from F6 (result lines, S3-S7, S11, S12)
- [memhub-lite PRD / TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH) (read 2026-11-23) - binding - L11, L12, L17, Public API, Data model, Simulation scenario 3 and gap S3 #8
- `.specs/STATE.md` AD-002, AD-011, AD-012, AD-015, AD-017, AD-018, AD-019, AD-020 - binding

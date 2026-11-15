# F3: Search and manage

**Approved**: 2026-11-15 - user: "approve and implement; Once it's done, push to main"

## Problem

After F2, an app can write typed memories, but the only way to read them back is `get(id)`, which needs
an id the app already holds. The maintenance assistant cannot ask "what do we know about E47 on
P-101". A technician cannot correct a profile, a lead cannot remove a wrong fix, and HR cannot erase
a leaving technician's personal memories. Every read path in the PRD (examples 2 to 4: the search
before the prompt, `dynamic_prompt`, the `search_memory` tool) is blocked on this. Pure vector search
is also known to miss codes: full memhub added hybrid search (#26, merged in #39) because fault codes,
bearing references and work-order ids (E47, 6205, WO_123) rank badly by meaning alone. The evidence
is issue #3, PRD L3, L13 and L20, and Simulation S3 #6 and #9.

When this ships, `search` returns the memories an app may see for a query. It finds E47 by keyword
and the rest by meaning, narrowed by a filter that runs inside the SQL, so `top_k` fills from
matches. Every hit says which leg found it. `get_all` lists memories without a query. `update` writes
a new version, `delete` archives or erases one memory, and `delete_all` erases a user's own memories.
A bad filter is refused before any SQL or model call.

## Shape

This ports full memhub's `filters.parse`, `_filter_sql`, `rules.fold` / `tokens` / `query_keywords` /
`keyword_rank` / `fuse` and its stopword files. It drops subject tiers, `widen`, area resolution,
query expansion, `valid_until` and the configurable weights. Every rule that changes what a caller
sees runs in `filters.py` (grammar, validation, SQL), `search.py` (keywords, ranking, fusion,
`min_similarity`) or `memory.py` (visibility, merge, permission). pytest reaches `filters.py` and
`search.py` with no database, and the rest through `Memory` on the real Postgres fixture with
`FakeEmbeddings`.

1. app -> `Memory.search` / `ScopedMemory.search` (exists, `memory.py`) - checks the ids (F1), `query`,
   `top_k`, `types` and `hybrid`, then hands `filters` and `types` to `filters.parse`
2. `filters.parse` (new, `filters.py`, door 3) - turns the filter dict into a `Filter` tree checked
   against memory.md's types, areas and entity types, or raises `ValidationError`. No SQL or model
   call has run yet
3. `Memory` (exists) - calls `embed_query(query)` once, then `search.run` (new, `search.py`)
4. `search.run` (new) - takes the query's keywords (tokens minus the en/fr/it and `search.stopwords`
   lists), then asks `Store` for both legs under one WHERE: the visibility clause plus
   `filters.to_sql(tree)`
5. `Store.vector_leg` / `Store.keyword_leg` (exists, new methods in `store.py`) - the vector leg is
   nearest-first, `LIMIT max(4·top_k, 20)`. The keyword leg is the folded-substring candidates plus
   the count of searchable rows
6. `search.run` (new) - keeps whole-token keyword hits and drops keywords held by more than 0.5 of
   searchable rows. It fuses by weighted reciprocal rank (1.0 / 1.0, K = 60), drops vector-only hits
   below `search.min_similarity` (AD-013) and keeps the first `top_k`. Out: `list[Hit]` (door 2)
7. app -> `get_all` -> `filters.parse` -> `Store.list` - one row per visible memory, its newest
   version, filtered by `status`. No embedding
8. app -> `update` -> `Store` reads the active version -> visibility and permission (AD-011, AD-012)
   -> merge (AD-015) -> `schema.check` (exists) -> `embed_query` -> `Store.replace`. In one
   transaction, `replace` inserts version n+1 as active and sets version n to archived. If another
   update took n+1 (`UNIQUE (memory_id, version)`), the update re-reads and merges once more.
   Out: `WriteResult` (exists)
9. app -> `delete` / `delete_all` -> `Store.archive` (status to `archived` in place), `Store.erase`
   (every version of one memory) or `Store.erase_user` (every user-scope row of the bound workspace
   and user, door 6)

```mermaid
sequenceDiagram
    participant App
    participant M as Memory (memory.py)
    participant F as filters.py
    participant S as search.py
    participant St as Store (store.py)
    App->>M: 1. search(query, top_k, types, filters, hybrid)
    M->>F: 2. parse(filters, types)
    F-->>M: 2. Filter tree or ValidationError (no SQL yet)
    M->>M: 3. embed_query(query) once
    M->>S: 3. run(query, vector, tree, top_k, hybrid)
    S->>St: 4-5. vector_leg(WHERE visible AND tree)
    S->>St: 4-5. keyword_leg(keywords, same WHERE)
    S-->>App: 6. fuse, min_similarity, top_k -> list[Hit]
    App->>M: 7. get_all(status, types, filters)
    M->>F: 7. parse
    M->>St: 7. list(WHERE visible AND tree)
    App->>M: 8. update(id, fields)
    M->>St: 8. active version, permission, merge, check, embed
    M->>St: 8. replace: insert n+1 active, archive n
    App->>M: 9. delete(id, hard) / delete_all()
    M->>St: 9. archive / erase / erase_user
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | `archived` was a status no code wrote. `update` (the version it replaces) and `delete` now write it. `get` reads `active` only and `history` reads every version, so both keep working unchanged |
| domain | A memory had exactly one version. It now has many, and at most one is `active`: `replace` archives n in the same transaction that inserts n+1. `Store.active` already takes the highest active version |
| domain | `roles` on `scope()` was stored and never read. `update` / `delete` on a workspace memory now check it against `settings.roles.approve` (AD-011) |
| stored data | nothing to migrate. No column or index changes, `SCHEMA_VERSION` stays 1. Rows with `entities`, `areas` or `observed_at` written by F4 / F5 are filtered with no change here |
| readers | `get`, `history` (S5, S6 criteria). F4 reconcile reads active rows. F6 `queue` lists candidates: `get_all(status="candidate")` is not the queue (`Out of scope`) |

```mermaid
erDiagram
    MEMORY ||--|{ MEMORY_VERSION : "has, one active at most"
    MEMORY_VERSION }o--o{ ENTITY_REF : "entities (jsonb), filtered by containment"
    MEMORY_VERSION }o--o{ AREA : "areas (text[]), declared in memory.md"
```

New: nothing in the database. `{p}_memory` gains new statuses written on existing rows (`archived`),
new version rows, and hard deletes.

```mermaid
stateDiagram-v2
    [*] --> active : add, user scope
    [*] --> candidate : add, workspace scope (F6 approves)
    active --> archived : update writes n+1 / delete(hard=False)
    active --> [*] : delete(hard=True) / delete_all (user scope)
    archived --> [*] : delete(hard=True) / delete_all (user scope)
    candidate --> [*] : delete(hard=True) / delete_all (user scope)
```

## Surface

None - no HTTP route or webhook. The Python methods, `Hit` and `Forbidden` are consumed outside, so
they are pinned as Landing doors 1, 2 and 5.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Public methods | On `Memory` (plus the id keywords) and `ScopedMemory` (none): `search(query, *, top_k=5, types=None, filters=None, hybrid=None) -> list[Hit]`; `get_all(*, status="active", types=None, filters=None) -> list[Record]`; `update(id, fields) -> WriteResult`; `delete(id, *, hard=False) -> None`; `delete_all() -> int` (memories erased). `widen=` is added by F4 | `get_all(type=)` as the PRD table writes it: `search` takes `types=` (a list), and one name for one idea is what agent tools pass on |
| 2. `Hit` | `class Hit(Record)`: every `Record` field plus `similarity: float` (1 − cosine distance) and `matched_by: Literal["vector", "keyword", "both"]`. No embedding, no score | a bare `Record` list: callers could not see why a hit came back (issue #3 "each hit carries `matched_by`") |
| 3. Filter grammar | a dict, or that dict as JSON text. Keys `entities`, `entity_type`, `types`, `areas`, `observed_at`, `content`, `AND`, `OR`, `NOT`; top-level keys ANDed. `entities`: `{"type", "id"}` or a list (any of); `id` is a string or one of `{"in": [..]}`, `{"prefix": ".."}`, `{"contains": ".."}`. `entity_type` / `areas`: a string or `{"in": [..]}`. `types`: a list. `observed_at`: `{"gte": d, "lte": d}`, ISO date or datetime, naive = UTC, a bare-date `lte` = through the end of that UTC day. `content`: `{"contains": ".."}`. `AND` / `OR`: a non-empty list of filters; `NOT`: one filter | full memhub's grammar with `valid_until` and tiers kept: lite has no expiry (lean cut #1) and no tiers until F4 |
| 4. Fixed ranking constants | weights 1.0 / 1.0, RRF K = 60, keyword max_df 0.5, legs `LIMIT max(4·top_k, 20)`, keywords ≥ 2 characters; none is a setting (lean cut #8) | `search.vector_weight` / `keyword_weight` / `keyword_max_df` settings: three keys nobody tunes in lite |
| 5. `Forbidden` | `class Forbidden(MemhubError, PermissionError)` in `errors.py`, exported from `memhub_lite`; message names the role: `"updating a workspace memory needs the 'approver' role"` (AD-012) | `ValidationError`: an app could not tell a bad call from a missing right |
| 6. What `delete_all` erases | `DELETE` of every row with `scope = 'user' AND workspace_id = <bound> AND user_id = <bound>`, every status and version. Workspace rows the user created stay with their `run_id` and `created_by` (AD-014) | erasing workspace rows `created_by` the user: plant fixes would vanish when a technician leaves (Simulation S3 #9) |
| 7. Package data | `src/memhub_lite/stopwords/{en,fr,it}.txt`, copied from full memhub (Snowball lists), read with `importlib.resources`, shipped in the wheel | shipping `pt.txt` too: lean cut #14 |

- Nothing else in this change is hard to reverse

## Criteria

### S1: Search finds a code by keyword and the rest by meaning (P0)

A query with a fault code finds the memory that holds it. A query in words finds memories by meaning.
Each hit says which leg found it.

**Acceptance Criteria**

1. WHEN a client scoped to `plant-a` / `tech-42` searches `"E47"` over the active fact `"Pump P-101 trips with fault (E47) after restart"` and 10 unrelated facts THEN the first hit SHALL be that fact with `matched_by == "keyword"`
   - `(E47)` is one token `e47` for the keyword leg, and not `e47` for `FakeEmbeddings`, so only the keyword leg finds it. That is the strong case
2. WHEN the query shares meaning but no keyword with a memory THEN it SHALL come back with `matched_by == "vector"`; WHEN both legs find it THEN `matched_by == "both"`
3. The system SHALL return every hit as a `Hit` carrying the `Record` fields, `similarity` and `matched_by`, and no embedding
4. The keyword leg SHALL match a keyword only a whole token after case and accent folding. Tokens split on whitespace, apostrophes and punctuation, except `-`, `_`, `/`, `.` between letters or digits
   - `"E4"` does not match `"E47"`; `"p-101"` matches `"P-101"`; `"PRÉFÈRE"` matches `"prefere"`; `"wo_123"` matches `"WO_123"`; `"101"` does not match `"P-101"`
5. The system SHALL order hits by `1.0/(60 + vector rank) + 1.0/(60 + keyword rank)` (a missing leg adds 0), ties by higher `similarity`, and stop at `top_k`
   - a row that is 2nd in both legs ranks above a row 1st in the vector leg alone (2/62 > 1/61)
6. IF a keyword is held by more than half of the searchable rows (visible and matching the filter) THEN it SHALL be ignored
   - 4 rows, `"pump"` in 3 → ignored; `"seal"` in exactly 2 of 4 → kept (strong case: `<=` 0.5, not `<`)
7. IF a hit was found by the vector leg only and its `similarity` is below `search.min_similarity` THEN it SHALL be left out; a `keyword` or `both` hit SHALL be kept whatever its similarity (AD-013)
   - `min_similarity: 0.3`: a vector-only hit at 0.2 → absent; a keyword hit at 0.2 → present; a vector-only hit at exactly 0.3 → present
8. The `search` method SHALL return only `active` rows of the bound workspace that are workspace scope or the caller's own user scope, from both legs
   - absent: a candidate, an archived version, `tech-17`'s user fact holding `E47`, a `plant-b` row holding `E47` (strong case: the keyword leg sees the same WHERE)
9. IF `top_k` is not an int ≥ 1 THEN `search` SHALL raise `ValidationError` naming `top_k` before any SQL or model call
   - `0`, `-1`, `"5"`, `True` → error; `1` → at most one hit
10. IF `query` is not a string with a non-blank character THEN `search` SHALL raise `ValidationError` naming `query` before any SQL or model call
11. WHEN `search` runs THEN it SHALL make exactly one `embed_query` call and no chat model call

### S2: Filters run inside the query (P0)

**Acceptance Criteria**

12. WHEN `filters` narrow the search THEN both legs SHALL apply them in SQL, so `top_k` fills from matching rows
    - 30 active facts nearer the query tagged `P-102`, 3 tagged `P-101`, `filters={"entities": {"type": "machine", "id": "P-101"}}`, `top_k=3` → exactly the 3 `P-101` facts (a filter applied after a `LIMIT` would return fewer)
13. WHEN `entities` names `{"type", "id"}` THEN a memory SHALL match when its `entities` contains that item; a list SHALL match any of its items
    - a fix on `[ABC123, ABC124]` matches a filter on `ABC123` and one on `ABC124` (PRD direct add); `[P-101, P-102]` as a list matches rows on either
14. WHEN an entity id is `{"in": [..]}`, `{"prefix": ".."}` or `{"contains": ".."}` THEN it SHALL match ids in the list, starting with or containing the text (case-sensitive)
    - `prefix "PRD_"`: `PRD_1` yes, `XPRD_1` no; `contains "RD_"`: both yes; `in ["A", "B"]`: `A` yes, `C` no
15. WHEN `entity_type` is given THEN a memory SHALL match when one of its entities has that type (or one of the `in` types)
16. WHEN `types` is given as a parameter or a filter key THEN only memories of those types SHALL match; IF both are given THEN `ValidationError`
17. WHEN `areas` is given THEN a memory SHALL match when its `areas` holds that area (or one of the `in` areas)
18. WHEN `observed_at` has `gte` / `lte` THEN the bounds SHALL be inclusive; a bare-date `lte` SHALL include its whole UTC day; a naive datetime SHALL be UTC
    - a row at `2026-10-31T23:30Z`: `lte "2026-10-31"` → match; `lte "2026-10-31T12:00:00"` → no match; `gte "2026-11-01"` → no match
19. WHEN `content` is `{"contains": text}` THEN a memory SHALL match when its content holds the text, ignoring case
    - `"seal"` matches `"Mechanical SEAL leak"`
20. WHEN filters combine THEN top-level keys SHALL be ANDed, `AND` / `OR` take lists, `NOT` takes one filter, and nested keys are ANDed
    - `{"NOT": {"entities": {"type": "machine", "id": "P-101"}}}` → rows without `P-101`, including rows with no entities; `{"OR": [{"types": ["fix"]}, {"areas": "pumps"}]}` → either
21. WHEN `filters` is the same dict as JSON text THEN the result SHALL be the same as for the dict

### S3: A bad filter is refused before any SQL or model call (P0)

**Acceptance Criteria**

22. IF a filter has an unknown key or operator, or a value of the wrong shape, THEN `search` and `get_all` SHALL raise `ValidationError` naming the key or operator, with zero pool checkouts and zero `embed_query` calls
    - `valid_until` → names it (no expiry in lite); `{"entities": {"type": "machine"}}` → names `id`; `{"observed_at": {"gt": "2026-10-01"}}` → names `gt`; `{"observed_at": {"gte": "yesterday"}}` → error; `{"OR": []}` → error; `{"NOT": [{}]}` → error; `{"content": "seal"}` → error; `{"entities": {"type": "machine", "id": {"suffix": "1"}}}` → names `suffix`; filters `"{not json"` → error; `filters=[...]` → error
23. IF a filter names a memory type, an area or an entity type that memory.md does not declare THEN `ValidationError` SHALL name it and list the declared ones, before any SQL
    - maintenance memory.md: `types: ["fixes"]` → lists `fix, machine_fact, profile`; `areas: "pump"` → lists `compressors, pumps`; `entity_type: "line"` → lists `machine, model, part`

### S4: get_all lists without a query (P0)

**Acceptance Criteria**

24. WHEN `get_all()` is called THEN it SHALL return, for every memory the caller may see (rule of criterion 8), its newest version when that version is `active`, newest `created_at` first, with no `embed_query` and no chat model call
25. WHEN `status` is `"candidate"`, `"archived"` or `"rejected"` THEN memories whose newest version has that status SHALL be returned; `None` SHALL return every visible memory's newest version; IF `status` is any other value THEN `ValidationError` before SQL
    - after `update` (v1 archived, v2 active): `get_all()` lists it once (v2), `get_all(status="archived")` does not list it; after `delete(id)`: `get_all()` omits it, `get_all(status="archived")` lists it once
26. The `get_all` method SHALL take `types` and `filters` with the grammar and checks of S2 and S3

### S5: update writes a new version (P0)

**Acceptance Criteria**

27. WHEN `tech-42` calls `update(id, {"content": "night shift, pumps line 2"})` on their own active user fact THEN it SHALL return one event `UPDATE` / `active` / version 2 with the new content. `get(id)` SHALL return version 2 and `history(id)` versions 1 `archived` and 2 `active`. Exactly one `embed_query` call SHALL be made
28. WHEN `update` gives some fields THEN they SHALL be merged over the active version's payload, the merged fields checked as a whole and the content re-rendered (AD-015); a text SHALL be `{"content": text}`
    - the S3 fix of F2 updated with `{"symptom": "P-101 vibrates at 7 mm/s"}` → payload keeps `steps` and `outcome`; content `"P-101 vibrates at 7 mm/s -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ"`
29. IF the merged fields fail `schema.check`, or change a keyed type's `key`, THEN `update` SHALL raise `ValidationError` naming the field, with no `embed_query` call and no row written (history unchanged)
    - `{"outcome": "not solved"}` → names `outcome`; `{"note": "x"}` → names `note`; `machine_fact` `{"key": "bearing"}` over `seal` → names `key`; `{"key": " Seal "}` over `seal` → accepted (same key, AD-008)
30. The new version SHALL keep `type`, `scope`, `entities`, `areas`, `evidence` and `observed_at` of the version it replaces, and SHALL take `created_by`, `run_id` and `agent_id` from the call
31. WHEN the memory is workspace scope THEN `update` SHALL succeed only for a caller whose `roles` holds `settings.roles.approve`, writing an `active` version (AD-011); IF the caller lacks it THEN `Forbidden` naming the role, with nothing embedded or written (AD-012)
    - `roles=["approver"]` → `UPDATE` / `active`; `roles=["technician"]` → `Forbidden` naming `approver`; config `roles: {approve: maintenance_lead}` with `roles=["approver"]` → `Forbidden` naming `maintenance_lead`
32. IF the id is not a memory the caller may see with an `active` version THEN `update` SHALL raise `NotFound`
    - another user's user fact, a `plant-b` memory, a random uuid, `"not-a-uuid"`, a workspace candidate, an archived memory → `NotFound`
33. WHEN two `update` calls on one memory change different fields at the same time THEN the memory SHALL end with versions 2 and 3, one `active`, and version 3 SHALL hold both changes

### S6: delete and delete_all (P0)

**Acceptance Criteria**

34. WHEN `delete(id)` is called THEN its active version SHALL become `archived` with no new version and no `embed_query`; `get(id)` SHALL raise `NotFound`; `history(id)` SHALL still return every version; `search` and `get_all()` SHALL omit it; it SHALL return `None`
35. WHEN `delete(id, hard=True)` is called THEN every version row of that memory SHALL be removed and `history(id)` SHALL raise `NotFound`; it applies to a memory whose newest version is `active`, `archived` or `candidate`
36. The `delete` method SHALL follow the visibility and permission rules of criteria 31 and 32: a workspace memory needs the approver role (`Forbidden` otherwise), an invisible id raises `NotFound`, and `delete(id)` on a memory with no active version raises `NotFound`
37. WHEN `delete_all()` is called by a client scoped to `plant-a` / `tech-17` THEN every user-scope row of `plant-a` / `tech-17` SHALL be removed (every version and status), and it SHALL return the number of memories removed. `tech-42`'s rows, `tech-17`'s rows in `plant-b`, and workspace rows `tech-17` created (active and candidate) SHALL stay, with `created_by` and `run_id` unchanged (AD-014)
    - Simulation S3 #9: M12 (user) gone; M11 (workspace candidate by tech-17, `run_id` `ticket-902`) stays with `run_id == "ticket-902"`
38. `delete_all` SHALL need no role, and SHALL return `0` when the user has nothing

### S7: Stopwords and hybrid per call (P1)

**Acceptance Criteria**

39. The keyword leg SHALL ignore tokens shorter than 2 characters and the English, French and Italian stopwords shipped in `memhub_lite/stopwords/`
    - query `"the seal of la pompe e47"` → keywords `seal`, `pompe`, `e47`; `"não"` stays a keyword (no Portuguese list)
40. WHEN `search.stopwords` lists words THEN they SHALL never count as keywords, folded like the query
    - `stopwords: [Pump]` → `"pump E47"` gives the keyword `e47` alone
41. WHEN `hybrid=False` THEN only the vector leg SHALL run (no keyword SQL) and every hit SHALL say `"vector"`; `hybrid=True` SHALL run both legs when `search.hybrid` is false; `hybrid=None` SHALL follow `search.hybrid`; IF `hybrid` is not a bool or None THEN `ValidationError`
42. WHEN no keyword is left after stopwords THEN `search` SHALL return the vector result with `matched_by == "vector"`
43. The built wheel SHALL contain `memhub_lite/stopwords/en.txt`, `fr.txt` and `it.txt`

### S8: The methods are public on both clients (P0)

**Acceptance Criteria**

44. The `memhub_lite` package SHALL export `Hit` and `Forbidden`. `ScopedMemory` SHALL offer `search`, `get_all`, `update`, `delete`, `delete_all` with no id arguments, and the `Memory` methods SHALL raise `ValidationError` for a missing `workspace_id`, `user_id` or `run_id` with zero pool checkouts

## Out of scope

| Excluded | Why |
| --- | --- |
| `widen=`, subject tiers, broader subjects, `require_filter` guard | F4 (machine-scoped memory, L9 / L13 `widen`) |
| `entities=`, `areas=`, `evidence=` on `add` | F4 and F5. F3 filters on what is stored; tests seed those columns through `Store.insert` |
| Review routing of an update (candidate until approved), `queue`, `approve`, `reject` | F6. AD-011: an allowed update is active at once |
| L17: amending a pending candidate | F6 / F7 |
| Restoring an archived memory | not in the PRD |
| `valid_until`, expiry, stale rows | lean cut #1 |
| Configurable fusion weights and `keyword_max_df` | lean cut #8 |
| Portuguese stopwords | lean cut #14 (PRD L20 still lists `pt`) |
| Area boosting, query expansion, `expanded_by`, area titles on hits | not in lite (lean review) |
| Pagination or a limit on `get_all` | not in the PRD signature; lite workspaces are small |
| A keyword index (`tsvector`, `pg_trgm`) | L20: "no index or migration" |
| Async (`psycopg.AsyncConnection`) | F1 refuses it |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Who may update / delete a workspace memory | approver role only, active at once | answered: "Approver role only (Recommended)" - AD-011 | y |
| Error for a refused change | new `Forbidden` | answered: "New Forbidden error (Recommended)" - AD-012 | y |
| `min_similarity` and keyword hits | vector-only hits only | answered: "Vector leg only (Recommended)" - AD-013 | y |
| `update` fields | merged over the active version | answered: "Merge (Recommended)" - AD-015 | y |
| `delete_all` and run ids | user-scope rows only; run ids stay | issue "Settle here" + Simulation gap S3 #9 recommendation - AD-014 | n |
| `get_all` filter by type | `types=` (a list), not the PRD table's `type=` | same name and shape as `search`; door 1 | n |
| Soft delete | the active row's status becomes `archived`, no new version | `history` already shows the status; no version for a non-edit | n |
| What `get_all(status=)` lists | one row per memory: its newest version, if its status matches | keeps an updated memory's old archived version out of `status="archived"` | n |
| Fields carried by `update` | `type`, `scope`, `entities`, `areas`, `evidence`, `observed_at` kept; `created_by`, `run_id`, `agent_id` from the call | Simulation S3 #6: "A person's edit, `created_by=user:tech-42`" | n |
| `update` / `delete` on a memory with no active version | `NotFound` (except `hard=True`) | approving a candidate is F6 `approve(fields=)` | n |
| Concurrent updates | re-read and merge once when version n+1 was taken | uses the existing `UNIQUE (memory_id, version)`; a second loss raises the database error | n |
| Return values | `delete` → `None`, `delete_all` → count of memories | L5 lists write events ADD / UPDATE / MERGE / PENDING / CONFLICT; a delete is none of them | n |
| Undeclared names in filters | memory types, areas and entity types not in memory.md raise `ValidationError` | catches typos that would silently return nothing | n |
| `content` contains | case-insensitive substring, accents not folded | full memhub `_filter_sql` | n |
| Filters as JSON text | accepted | a model's tool call sends the object as text (full memhub) | n |
| A top-level `entities` list | any of, in one query | tiers come with `widen` in F4 | n |
| Stopword languages | en, fr, it | issue #3 and lean cut #14; PRD L20 is older | n |
| `get_all` order | newest `created_at` first | the latest knowledge first | n |

**Open questions:** none - all resolved or logged above.

## Differences from the source

None - no capture or design binds this feature. The binding sources are issue #3 and the PRD/TDD text.
Two deliberate changes to the PRD text are listed in Assumptions: `get_all(types=)` for the table's
`type=`, and no `pt` stopwords (lean cut #14).

## Sources

- [Issue #3 F3: Search and manage](https://github.com/jooaobrum/memhub-lite/issues/3) - binding - scope, "Done when", lean rules (fixed fusion 1.0 / 1.0, max_df 0.5; no expiry), "Settle here" on `delete_all`
- [memhub-lite PRD / TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH) (read 2026-11-14) - binding - L3, L13, L20, the Public API table, the maintenance examples 2 to 4, Simulation S3 #6 and #9 and its gaps table, Lean review cuts #1, #8, #14
- full memhub `main` (`src/memhub/filters.py`, `storage/postgres.py` `_filter_sql` / `keyword_search`, `storage/rules.py` `fold` / `tokens` / `query_keywords` / `keyword_rank` / `fuse`, `stopwords/`) - non-binding - code to copy and cut down
- `.specs/STATE.md` AD-002, AD-008, AD-011 to AD-015 - binding - decisions this plan conforms to

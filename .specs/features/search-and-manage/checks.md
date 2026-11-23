# F3: Search and manage - checks

Mutations: 4
Build: `uv run ruff check src tests`; `uv run python -m compileall -q src`
Plan: `.specs/features/search-and-manage/plan.md`

44 checks in 8 slices · 7 one-way doors · 0 open

## Checks

### S1 - Search finds a code by keyword and the rest by meaning

**C1** - Scoped to `plant-a` / `tech-42`, `search("E47")` over the active fact `"Pump P-101 trips with fault (E47) after restart"` and 10 unrelated facts returns that fact first with `matched_by == "keyword"` (AC 1)
Proof: `uv run pytest tests/test_search.py -k "code_found_by_keyword"`

**C2** - A memory sharing words with the query only through the vector leg comes back `matched_by == "vector"`; one found by both legs comes back `"both"` (AC 2)
Proof: `uv run pytest tests/test_search.py -k "matched_by_vector_and_both"`

**C3** - Every hit is a `Hit` (a `Record` subclass) with `similarity` (float) and `matched_by`, and its dump has no `embedding` key (AC 3)
Proof: `uv run pytest tests/test_search.py -k "hit_shape"`

**C4** - Whole-token folded match: `"E4"` misses `"E47"`; `"p-101"` hits `"P-101"`; `"PRÉFÈRE"` hits `"prefere"`; `"wo_123"` hits `"WO_123"`; `"101"` misses `"P-101"` (AC 4)
Proof: `uv run pytest tests/test_filters.py -k "whole_token_match"`
Proof: `uv run pytest tests/test_search.py -k "keyword_leg_whole_token"`

**C5** - Fusion: score `1/(60+rank_v) + 1/(60+rank_k)`; a row 2nd in both legs ranks above a row 1st in the vector leg alone; ties go to higher similarity; the result stops at `top_k` (AC 5)
Proof: `uv run pytest tests/test_filters.py -k "fusion_order"`

**C6** - With 4 searchable rows, `"pump"` in 3 is ignored (its keyword-only rows are absent) and `"seal"` in exactly 2 is kept (AC 6)
Proof: `uv run pytest tests/test_filters.py -k "max_df"`
Proof: `uv run pytest tests/test_search.py -k "max_df_over_searchable_rows"`

**C7** - `min_similarity: 0.3`: a vector-only hit at 0.2 is absent, a keyword hit at 0.2 is present, a vector-only hit at exactly 0.3 is present (AC 7, AD-013)
Proof: `uv run pytest tests/test_filters.py -k "min_similarity_vector_only"`
Proof: `uv run pytest tests/test_search.py -k "min_similarity_keeps_keyword_hits or min_similarity_boundary_is_inclusive"`

**C8** - Search returns only active rows of the bound workspace (workspace scope or own user scope): a candidate, an archived version, `tech-17`'s user fact holding `E47` and a `plant-b` row holding `E47` are all absent, with hybrid on (AC 8)
Proof: `uv run pytest tests/test_search.py -k "search_visibility"`

**C9** - `top_k` of `0`, `-1`, `"5"`, `True` raises `ValidationError` naming `top_k` with 0 pool checkouts and 0 embed calls; `top_k=1` returns at most one hit (AC 9)
Proof: `uv run pytest tests/test_search.py -k "top_k_rules"`

**C10** - `query` of `""`, `"   "`, `None`, `5` raises `ValidationError` naming `query` with 0 pool checkouts and 0 embed calls (AC 10)
Proof: `uv run pytest tests/test_search.py -k "query_rules"`

**C11** - One `search` makes exactly 1 `embed_query` call and 0 chat model calls, with hybrid on and off (AC 11)
Proof: `uv run pytest tests/test_search.py -k "one_embedding_per_search"`

### S2 - Filters run inside the query

**C12** - 30 active facts nearer the query tagged `P-102` and 3 tagged `P-101`; `filters={"entities": {"type": "machine", "id": "P-101"}}`, `top_k=3` returns exactly the 3 `P-101` facts, with hybrid on and off (AC 12)
Proof: `uv run pytest tests/test_search.py -k "filter_inside_query_fills_top_k"`

**C13** - A memory on `[ABC123, ABC124]` matches a filter on `ABC123` and one on `ABC124`; the list `[P-101, P-102]` matches rows on either and not a row on `P-103` (AC 13)
Proof: `uv run pytest tests/test_search.py -k "entities_containment"`

**C14** - Entity id ops: `prefix "PRD_"` matches `PRD_1` not `XPRD_1`; `contains "RD_"` matches both; `in ["A", "B"]` matches `A` not `C` (AC 14)
Proof: `uv run pytest tests/test_search.py -k "entity_id_operators"`

**C15** - `entity_type: "part"` matches a memory with any `part` entity and not one with only a `machine`; `{"in": ["part", "model"]}` matches either (AC 15)
Proof: `uv run pytest tests/test_search.py -k "entity_type_filter"`

**C16** - `types=["fix"]` and `filters={"types": ["fix"]}` each return only `fix` memories; both at once raise `ValidationError` (AC 16)
Proof: `uv run pytest tests/test_search.py -k "types_filter"`

**C17** - `areas: "pumps"` matches a memory whose `areas` holds `pumps` and not one holding only `compressors`; `{"in": ["pumps", "compressors"]}` matches both (AC 17)
Proof: `uv run pytest tests/test_search.py -k "areas_filter"`

**C18** - A row observed `2026-10-31T23:30Z`: `lte "2026-10-31"` matches; `lte "2026-10-31T12:00:00"` does not; `gte "2026-11-01"` does not; `gte "2026-10-31T23:30:00+00:00"` matches (inclusive) (AC 18)
Proof: `uv run pytest tests/test_search.py -k "observed_at_bounds"`

**C19** - `content: {"contains": "seal"}` matches `"Mechanical SEAL leak"` and not `"bearing noise"` (AC 19)
Proof: `uv run pytest tests/test_search.py -k "content_contains"`

**C20** - `NOT entities P-101` returns rows without `P-101` including rows with no entities; `OR [types fix, areas pumps]` returns either; `AND [...]` and top-level keys require both (AC 20)
Proof: `uv run pytest tests/test_search.py -k "combinators"`

**C21** - The same filter as JSON text returns the same ids as the dict (AC 21)
Proof: `uv run pytest tests/test_search.py -k "filters_as_json_text"`

### S3 - A bad filter is refused before any SQL or model call

**C22** - Each malformed filter raises `ValidationError` naming its key or operator, from `search` and from `get_all`, with 0 pool checkouts and 0 embed calls: `valid_until`; entities without `id`; `observed_at.gt`; `gte "yesterday"`; `OR []`; `NOT [{}]`; `content "seal"`; id op `suffix`; `"{not json"`; a list (AC 22)
Proof: `uv run pytest tests/test_filters.py -k "malformed_filters"`
Proof: `uv run pytest tests/test_search.py -k "bad_filter_before_sql"`

**C23** - Against the maintenance memory.md: `types ["fixes"]` lists `fix, machine_fact, profile`; `areas "pump"` lists `compressors, pumps`; `entity_type "line"` lists `machine, model, part`; each before any SQL (AC 23)
Proof: `uv run pytest tests/test_filters.py -k "undeclared_names"`

### S4 - get_all lists without a query

**C24** - `get_all()` returns the newest active version of every visible memory, newest `created_at` first, excluding another user's user rows and another workspace, with 0 embed and 0 chat calls (AC 24)
Proof: `uv run pytest tests/test_manage.py -k "get_all_lists_visible_active"`

**C25** - `status` `candidate` / `archived` / `rejected` / `None` select by the newest version's status; after `update` the memory is listed once by `get_all()` and not by `status="archived"`; after `delete` it is listed once by `status="archived"`; `status="deleted"` raises `ValidationError` with 0 checkouts (AC 25)
Proof: `uv run pytest tests/test_manage.py -k "get_all_status"`

**C26** - `get_all(types=["fix"])` and `get_all(filters={"entities": ...})` narrow the list; `types` given twice raises (AC 26)
Proof: `uv run pytest tests/test_manage.py -k "get_all_filters"`

### S5 - update writes a new version

**C27** - `tech-42` updates their own fact: one event `UPDATE` / `active` / version 2 with the new content; `get` gives version 2; `history` gives v1 `archived` and v2 `active`; exactly 1 embed call (AC 27)
Proof: `uv run pytest tests/test_manage.py -k "update_own_user_memory"`

**C28** - The F2 fix updated with `{"symptom": "P-101 vibrates at 7 mm/s"}` keeps `steps` and `outcome` and renders `"P-101 vibrates at 7 mm/s -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ"`; a text update on a `fact` sets `content` (AC 28, AD-015)
Proof: `uv run pytest tests/test_manage.py -k "update_merges_fields"`

**C29** - `{"outcome": "not solved"}` names `outcome`; `{"note": "x"}` names `note`; `machine_fact` `{"key": "bearing"}` over `seal` names `key`; each with 0 embed calls and history unchanged; `{"key": " Seal "}` is accepted (AC 29)
Proof: `uv run pytest tests/test_manage.py -k "update_refusals"`

**C30** - The new version keeps `type`, `scope`, `entities`, `areas`, `evidence`, `observed_at`, and takes `created_by`, `run_id`, `agent_id` from the call (AC 30)
Proof: `uv run pytest tests/test_manage.py -k "update_carries_fields"`

**C31** - Workspace memory: `roles=["approver"]` → `UPDATE` / `active`; `roles=["technician"]` → `Forbidden` naming `approver`, 0 embed calls, history unchanged; with `roles: {approve: maintenance_lead}`, `roles=["approver"]` → `Forbidden` naming `maintenance_lead` (AC 31, AD-011, AD-012)
Proof: `uv run pytest tests/test_manage.py -k "update_workspace_needs_approver"`

**C32** - `update` raises `NotFound` for another user's user fact, a `plant-b` memory, a random uuid, `"not-a-uuid"`, a workspace candidate, an archived memory (AC 32)
Proof: `uv run pytest tests/test_manage.py -k "update_not_found"`

**C33** - Two threads update different fields of one memory at once: the memory ends with versions 1-3, exactly one `active`, and version 3 holds both changes (AC 33)
Proof: `uv run pytest tests/test_manage.py -k "concurrent_updates"`

### S6 - delete and delete_all

**C34** - `delete(id)` returns `None`, makes 0 embed calls, writes no new version; `get` raises `NotFound`; `history` still returns every version with the last `archived`; `search` and `get_all()` omit it (AC 34)
Proof: `uv run pytest tests/test_manage.py -k "soft_delete_archives"`

**C35** - `delete(id, hard=True)` removes every version (`history` raises `NotFound`, 0 rows left for that `memory_id`), for a memory whose newest version is `active`, `archived` or `candidate` (AC 35)
Proof: `uv run pytest tests/test_manage.py -k "hard_delete"`

**C36** - `delete` on a workspace memory without the approver role raises `Forbidden` and leaves it active; on another user's user memory raises `NotFound`; soft `delete` on an archived memory raises `NotFound` (AC 36)
Proof: `uv run pytest tests/test_manage.py -k "delete_permissions"`

**C37** - `delete_all()` for `plant-a` / `tech-17` removes all of their user rows (every version and status) and returns that memory count; `tech-42`'s rows, `tech-17`'s rows in `plant-b`, and workspace rows `tech-17` created (active and candidate) stay with `created_by` and `run_id == "ticket-902"` unchanged (AC 37, AD-014)
Proof: `uv run pytest tests/test_manage.py -k "delete_all_erases_user_rows"`

**C38** - `delete_all()` with `roles=()` returns the count erased (no `Forbidden`), and returns `0` for a user with nothing (AC 38)
Proof: `uv run pytest tests/test_manage.py -k "delete_all_no_role_and_empty"`

### S7 - Stopwords and hybrid per call

**C39** - `query_keywords("the seal of la pompe e47")` is `["seal", "pompe", "e47"]`; `"não"` stays a keyword; a one-character token is dropped (AC 39)
Proof: `uv run pytest tests/test_filters.py -k "builtin_stopwords"`

**C40** - With `stopwords: [Pump]`, `"pump E47"` gives `["e47"]` (AC 40)
Proof: `uv run pytest tests/test_filters.py -k "project_stopwords"`
Proof: `uv run pytest tests/test_search.py -k "project_stopwords_setting"`

**C41** - `hybrid=False` runs no keyword SQL and every hit says `"vector"` (the C1 fact is not found by `"E47"`); `hybrid=True` finds it with `search.hybrid: false`; `hybrid=None` follows the setting; `hybrid="yes"` raises `ValidationError` (AC 41)
Proof: `uv run pytest tests/test_search.py -k "hybrid_per_call"`

**C42** - A query made only of stopwords returns the vector result, every hit `matched_by == "vector"` (AC 42)
Proof: `uv run pytest tests/test_search.py -k "no_keyword_left"`

**C43** - The built wheel contains `memhub_lite/stopwords/en.txt`, `fr.txt`, `it.txt` (AC 43)
Proof: `uv run pytest tests/test_packaging.py -k "stopwords_in_wheel"`

### S8 - The methods are public on both clients

**C44** - `memhub_lite` exports `Hit` and `Forbidden` (`Forbidden` is a `MemhubError` and a `PermissionError`); `ScopedMemory` offers the five methods without ids; each `Memory` method with a missing `run_id` raises `ValidationError` with 0 pool checkouts (AC 44)
Proof: `uv run pytest tests/test_manage.py -k "public_surface"`

## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (7) | 1 methods C44 C24 C27 C34 C37 · 2 `Hit` C3 · 3 filter grammar C13-C23 · 4 ranking constants C5 C6 · 5 `Forbidden` C31 C36 C44 · 6 `delete_all` C37 · 7 package data C43 C39 | - |
| filter keys (9) | `entities` C13 · `entity_type` C15 · `types` C16 · `areas` C17 · `observed_at` C18 · `content` C19 · `AND` C20 · `OR` C20 · `NOT` C20 | - |
| filter operators (5) | `in` C14 C15 C17 · `prefix` C14 · `contains` C14 C19 · `gte` C18 · `lte` C18 | - |
| malformed filters, AC 22 (10) | C22 table-driven over all 10, through `search` and `get_all` | - |
| undeclared names, AC 23 (3) | type C23 · area C23 · entity type C23 | - |
| `matched_by` values (3) | `vector` C2 C41 C42 · `keyword` C1 · `both` C2 | - |
| token rule examples, AC 4 (5) | `E4` C4 · `p-101` C4 · `PRÉFÈRE` C4 · `wo_123` C4 · `101` C4 | - |
| max_df boundary, AC 6 (2) | 3 of 4 C6 · 2 of 4 C6 | - |
| min_similarity, AC 7 (3) | vector 0.2 C7 · keyword 0.2 C7 · vector 0.3 C7 | - |
| invisible rows, AC 8 (4) | candidate C8 · archived C8 · other user C8 · other workspace C8 | - |
| `get_all` statuses (5) | `active` C24 · `candidate` C25 · `archived` C25 · `rejected` C25 · `None` C25 | - |
| update examples, AC 29 (4) | `outcome` C29 · `note` C29 · `key` C29 · ` Seal ` C29 | - |
| update NotFound, AC 32 (6) | other user C32 · other workspace C32 · random uuid C32 · bad uuid C32 · candidate C32 · archived C32 | - |
| who may change (4) | owner user memory C27 · approver workspace C31 · non-approver workspace C31 C36 · renamed approve role C31 | - |
| hard-delete starting states (3) | `active` C35 · `archived` C35 · `candidate` C35 | - |
| `delete_all` survivors, AC 37 (4) | other user C37 · other workspace C37 · workspace active C37 · workspace candidate C37 | - |
| `hybrid` values (4) | `False` C41 · `True` C41 · `None` C41 · invalid C41 | - |
| stopword lists (4) | en C39 · fr C39 · it C39 · project C40 | - |
| clients (2) | `Memory` with ids C44 · `ScopedMemory` C1-C42 | - |

- Claims naming a refusal (C9, C10, C16, C22, C23, C25, C29, C31, C32, C36, C41, C44) assert the error type and each named value
- Claims "before any SQL" use `DuckPool.checkouts == 0` and `FakeEmbeddings.calls == 0`

## Swept

- validation: C9, C10, C22, C23, C25, C29, C41
- failure modes: C29 (nothing written on refusal), C31 (nothing written on Forbidden)
- idempotency: C34 / C36 (soft delete twice: second is `NotFound`), C38 (`delete_all` on nothing returns 0)
- authorization: C8, C31, C32, C36, C37
- concurrency: C33
- data lifecycle: C34, C35, C37, C30 (fields carried across versions)
- dependency failure: n/a - the embedder is called once as in F1; a raising embedder writes nothing because it runs before the write (C29 shape)
- state transitions: C27 (active → archived on update), C34 (active → archived), C35 (any → gone), C32 (candidate / archived not updatable)
- observability: n/a - no logging requirement; errors carry their own messages

## Handoff

- **Settled mid-build:** (1) `min_similarity` is applied to the vector leg itself, so a row below it that the keyword leg finds is a `keyword` hit (AC 1 and AC 7 both call such a row a keyword hit; with the filter only after fusion it would be `both`). AD-013's outcome is unchanged: vector-only hits below the bar are dropped, keyword hits kept. (2) `get_all` lists a memory under its *current* version: the active one if any, else the newest (F4 writes a `candidate` change above an active version; with "newest version" such a memory would vanish from `get_all()`). AC 25's examples hold under both readings. (3) `update` writes `created_by = "user:<user_id>"` (AD-020, F4), which refines AC 30's "from the call". (4) `test_clean_install_exports_and_three_dependencies` (F1 C1) now installs with `--no-cache`: uv reused a stale 0.1.0 wheel that lacked `Hit`
- **Dispatched:** none - no independent Verifier sub-agent was started (not asked for); mutations were injected by the author's script
- **Boundary:** see `proofs.md`
- **Abandoned:** none
- **Walked:** n/a - no screen

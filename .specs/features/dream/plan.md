# F14: Dream (curator: flags, expiry, cleanup, team promotion, tools)

**Approved**: 2026-11-23 - user: "ok pull from origin and implement" (also accepting E14 and the backfill `expired` drop); built on a new worktree from `origin/main` ("new worktree on main actually")

## Problem

memhub-lite only changes memory when someone writes: an `add`, a page write, or a review. Nothing comes back to
what is already stored. Short-lived notes ("P-101 is down for the shift") stay in force forever, because lite has no
expiry (lean cut #1). Duplicates written before a rule existed, or in different words, sit side by side. Two techs'
notes can contradict each other with nobody told. The same fact noted by three people stays three personal notes
and never becomes team knowledge. An agent that finds a memory wrong can only edit it in place (`write_page`). It
has no way to say "this is wrong" or "this is missing" and leave the fix to someone who can check.

The evidence is issue #17: its stage table, golden rule, trigger and tools sections. The research behind it is
Letta sleep-time agents, Claude Code Auto Dream, LangChain's *Knowledge factory* ("agents flag, one curator fixes"),
and two 2026 papers showing that consolidation turns hearsay into fact. The source gives no incident.

When this ships, `Memory.dream(workspace_id)` is one call that the app, a cron job or a person runs. When the
workspace is due, it:
- triages what agents reported
- expires memories past their type's `ttl:`
- merges duplicates and flags contradictions
- proposes team memories that 3 users noted
- suggests new memories that cite existing ones

Anything that changes team knowledge waits in the existing review queue. With `tools=`, the stages that call the
model may look things up with the main agent's own tools. `Memory.report(...)` lets an agent flag knowledge that is
wrong or missing.

## Shape

This reuses:
- F4: reconcile (`comparable`, `same_text`, `merge_evidence`, `Store.peers`)
- F5: reason codes and `injection()`
- F6: review (`queue`, `approve`, `reject`, flags, archive proposals with `payload._action = "archive"`)
- F7: `propose` and the rejected-repeat refusal
- F11: subjects and isolate types

A new module, `dream.py`, holds the trigger, the stages and the tool loop. `Memory` gains `dream`, `dream_due` and
`report`. `Store` gains the dream state and the queries for each stage. pytest reaches everything through `Memory`
on the Postgres fixture. Unit-level checks use `FakeChatModel`; the e2e suite uses a scripted LangChain chat model
with `bind_tools` and real `@tool` tools.

1. app / cron / person → `Memory.dream(workspace_id, *, force=False, tools=None)` (new, `memory.py`) → `dream.run`
2. `dream.due` (new): reads the dream state row and the workspace's newest write, open flags and expired rows. Returns `DreamDue(due, reason)`. Not due → `DreamReport(skipped=<reason>)`, after one read and no write
3. lease: `Store.claim_dream(ws, lease)` (new): one `UPDATE … WHERE running_until IS NULL OR running_until < now() RETURNING`. Not claimed → `DreamReport(skipped="running")`
4. stages in fixed order, each in its own transaction (`Store.tx()`): **triage → expire → overlap → contradiction → promote → suggest**
5. LLM stages (triage, contradiction, suggest) go through `dream.ask(llm, tools, prompt, schema, budget)` (new). With tools: up to `tool_calls` rounds of `llm.bind_tools(tools).invoke(messages)`, each tool run with `tool.invoke(args)`; then one `llm.with_structured_output(schema).invoke(messages)`
6. every write goes through existing paths: `Store.write` (versions and archive), `Memory._propose` / `_write` (candidates with reconcile and the rejected check), and flag rows built like F12's `_flag`
7. `Store.finish_dream(ws, last_row_seen, counts)` (new): moves the watermark, clears the lease, saves the counts → `DreamReport`

```mermaid
sequenceDiagram
    participant C as App / cron / person
    participant M as Memory.dream
    participant D as dream.py
    participant L as llm (+ app tools)
    participant S as Store (Postgres)
    C->>M: 1. dream("plant-a", tools=agent_tools)
    M->>D: 2. due?
    D->>S: state, newest write, open flags, expired rows
    D-->>C: skipped: <reason> (not due)
    D->>S: 3. claim lease
    loop 4. triage, expire, overlap, contradiction, promote, suggest
      D->>S: read the stage's rows
      D->>L: 5. ask (LLM stages only; tool rounds ≤ tool_calls)
      D->>S: 6. one transaction: archive / flag / candidate / merge
    end
    D->>S: 7. finish: watermark, counts, lease cleared
    D-->>C: DreamReport
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | **Dream actor**: every dream write has `created_by = "dream"`, `agent_id = "dream"` and `run_id = "dream-<workspace>-<UTC date>"`. A workspace row the dream proposes has `user_id = "dream"` |
| domain | **Attached to a machine** = the row has an entity whose type is `isolate` in memory.md (machine, model). Such a row is never archived by the dream |
| domain | **Last confirmed** = `max(observed_at, created_at of the memory's newest version, created_at of its newest dismissed expiry flag)`. **Expired** = `now - last confirmed > ttl` |
| domain | **Dream flag** = a `flag` row with `payload._dream` in `expired`, `contradiction` or `overlap`, and evidence `{"kind": "memory", "id": <target>}` (one entry per target). The dream writes at most one open flag per (kind, target set) |
| domain | **Report flag** = a `flag` row written by `report`. `payload` = `{"content": text, "_report": "wrong" \| "missing", "_suggestion": str?}`; evidence `{"kind": "memory", "id": <target>}` when `memory_id` is given, plus `{"kind": "run", "id": run_id}` |
| domain | **Triage note** = when triage cannot fix a report flag, it writes version n+1 of the flag, still `flag`, with `payload._triage = "<reason>"`. A flag with `_triage` is not triaged again |
| domain | **Source evidence** = `{"kind": "source", "id": "<tool name>", "quote": "<passage>"}`. The quote must appear in that tool's output |
| stored data | **New table `<prefix>_dream`** (upgrade step 4): `workspace_id text PRIMARY KEY, last_dream_at timestamptz, last_row_seen timestamptz, running_until timestamptz, counts jsonb NOT NULL DEFAULT '{}'`. No column is added to the memory table |
| schema | `ttl:` option (`<n>h`, `<n>d`, `<n>w`). `TypeSpec.ttl: timedelta \| None` |
| config | `dream:` settings: `every` (24h), `min_new` (20), `quiet` (15m), `max_pending` (30), `promote_k` (3), `suggest_min` (5), `tool_calls` (3), `tool_budget` (50), `lease` (1h). Durations as `<n>m/h/d` |
| review | `approve` of a candidate whose evidence names a report flag (`{"kind": "flag", "id"}`) also archives that flag in the same transaction |
| tests | `tests/test_example_memory.py` size test: `≤ 10` modules / `≤ 3500` lines becomes `≤ 11` / `≤ 4000` (AD-043) |
| readers | F6 `queue` lists dream rows unchanged. F11 pages show nothing new: flags and candidates are not memory lines |

```mermaid
stateDiagram-v2
    [*] --> open_flag: report() / dream flag
    open_flag --> candidate_fix: triage proposes (linked flag)
    open_flag --> triaged_flag: triage cannot fix (_triage note)
    candidate_fix --> active: approve (flag archived too)
    candidate_fix --> rejected: reject (never proposed again)
    triaged_flag --> archived: reviewer dismisses
    open_flag --> archived: reviewer dismisses (expiry flag = "still true")
    active --> archived: expire, user scope, no machine, unreviewed
    active --> archive_proposal: overlap, workspace scope
```

## Surface

None. There is no route: the app, a cron script or a person calls the methods. `examples/maintenance/dream.py`
shows the cron or manual use.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Methods | `Memory.dream(workspace_id: str, *, force: bool = False, tools: list \| None = None) -> DreamReport`; `Memory.dream_due(workspace_id: str) -> DreamDue`; `Memory.report(text: str, *, subjects=None, memory_id=None, suggestion: str \| None = None, scope: str \| None = None, workspace_id=, user_id=, run_id=, agent_id=, roles=) -> Record`, plus `ScopedMemory.report(...)`. `DreamDue`, `DreamReport` exported from `memhub_lite` | a `Dreamer` class: one more object for the app to build |
| 2. Report shapes | `DreamDue(due: bool, reason: str)`. `DreamReport(workspace_id, skipped: str \| None, counts: dict[str, int], proposals: list[str], drops: list[Dropped], tool_calls: int, notes: list[str])`, where `proposals` are memory ids and `notes` include `backpressure: …` and `tool budget spent` | free text |
| 3. Stored state | the new `<prefix>_dream` table (columns above) | the `_runs` table with `thread_id = "__dream__"`: mixes two meanings in one row |
| 4. Single run | a lease column (`running_until = now() + dream.lease`), taken by one conditional `UPDATE`, cleared at the end; a crashed run's lease expires | a session advisory lock: a pool connection is not held for the whole dream, and a lost connection leaves it unclear |
| 5. `ttl:` | `ttl: 7d` per type, units `h`, `d`, `w`, integer ≥ 1. Absent = never expires. A bad value → `ConfigError("<type>.ttl: …")` | a project-wide default ttl: a fix should never expire |
| 6. Dream rows | `created_by = "dream"`, `agent_id = "dream"`, `run_id = dream-<ws>-<YYYY-MM-DD>`. Dream flags carry `payload._dream`; report flags `payload._report` | a reserved user id per stage |
| 7. Tools | `tools` = objects with `.name` and `.invoke(dict)`, bound with `llm.bind_tools(tools)`. Tool messages are passed as `{"role": "tool", "content", "tool_call_id"}` dicts, so memhub-lite imports no LangChain module | importing `langchain_core` (a 4th runtime dependency) |
| 8. Archive by dream | version n+1 with `status = "archived"`, `created_by = "dream"`, `reviewed_by = "auto"`; n archived | flipping n's status: no trace of who archived |

- Nothing else in this change is hard to reverse

## Criteria

### S1: Trigger and run (P0)

**Acceptance Criteria**

1. `dream_due(ws)` SHALL be due when all hold:
   - `now - last_dream_at ≥ dream.every` (no state row = never dreamed)
   - at least one of: ≥ `dream.min_new` rows created after `last_row_seen`; ≥ 1 open report flag; ≥ 1 active row expired by its type's `ttl`
   - the workspace's newest `created_at` is older than `dream.quiet`
   
   Else not due, with `reason` naming the first failing check (`time: next in 5h`, `material: 3 new rows`, `quiet: last write 3m ago`). One read, no write
2. `dream(ws)` SHALL return `DreamReport(skipped=<reason>)` with no write when not due. `force=True` SHALL skip the three checks, never the lease
3. WHEN another dream holds an unexpired lease THEN `dream` SHALL return `skipped="running"` at once. An expired lease SHALL be taken over
4. Each stage SHALL commit in its own transaction. The watermark and `last_dream_at` SHALL move only after the last stage. WHEN a stage raises THEN the lease SHALL be cleared, the error raised, and the stages already committed SHALL stay
5. A second `dream(ws, force=True)` on an unchanged workspace SHALL write no row
6. IF `workspace_id` is missing or blank, `force` is not a bool, or `tools` is not a list of objects with `name` and `invoke` THEN `ValidationError` before any SQL or model call
7. **Backpressure:** WHEN ≥ `dream.max_pending` dream-created candidates and flags wait in the workspace THEN the dream SHALL run expire (archive only), overlap (user-scope merge only) and the report, skip every other write, and add `backpressure: <n> waiting` to `notes`

### S2: Report (P0)

**Acceptance Criteria**

8. `report(text, memory_id=mid, suggestion=s)` SHALL write one `flag` row:
   - type and scope = the target's; payload `{"content": text, "_report": "wrong", "_suggestion": s}`
   - evidence `[{"kind": "memory", "id": mid}, {"kind": "run", "id": run_id}]`; the target's entities
   - `created_by` = the caller
   
   It SHALL make 0 model calls, never change the target, and return the flag `Record`
9. `report(text, subjects=[…])` without `memory_id` SHALL write a `_report: "missing"` flag:
   - type = the first memory.md type the scope may hold
   - scope = `scope` or `workspace`
   - entities = the normalised subjects
10. IF the target does not exist or the caller cannot see it THEN `NotFound`. IF the text is blank or a subject is not `{type, id}` of a declared entity THEN `ValidationError`. Both before any write

### S3: Triage flags (P0)

**Acceptance Criteria**

11. Triage SHALL read open report flags with no `_triage` and no pending linked candidate, oldest first. It SHALL make one `ask` per flag. The prompt SHALL hold the flag text, its suggestion, the target's content and evidence quotes, and the target's subjects
12. The answer SHALL be `fix` (fields for the target), `new` (type and fields), or `none` (a reason), each with `quotes`. Every quote SHALL appear in the flag's text or suggestion, the target's evidence, or a tool output from this item. Else the item is dropped `ungrounded`
13. `fix` → version n+1 of the target as a `candidate` (target n stays active), evidence + `{"kind": "flag", "id": <flag>}` + its source entries. `new` → a candidate through `propose` (rejected-repeat refusal kept), with the same evidence. Both SHALL wait for review whatever the review rule says
14. `none`, a drop, or a model failure → the flag's version n+1 with `_triage: "<reason>"` (`not enough evidence`, `<reason code>: …`, `model failed`), still `flag`, and never triaged again
15. WHEN a reviewer approves a triage candidate THEN its linked flag SHALL be archived in the same transaction. WHEN they reject it THEN the flag SHALL stay open with `_triage: "fix rejected"`
16. Triage SHALL never read dream flags (`_dream`) or flags written by `write_page` / `check_line`. Those wait for a person

### S4: Expire (P0)

**Acceptance Criteria**

17. An active row of a type with `ttl` SHALL be expired when `now - last confirmed > ttl`. A MERGE or edit (a new version) SHALL renew it
18. An expired **user-scope** row that is **not attached to a machine** and whose `reviewed_by` is null or `auto` SHALL be archived: version n+1 `archived`, `created_by = "dream"`, `reviewed_by = "auto"`
19. Any other expired row SHALL stay active and get one dream flag `_dream: "expired"`, content `past its ttl (<ttl>), still true? #<id> <content>`. This covers user scope attached to a machine, workspace scope, and rows a person reviewed. At most one open expiry flag per memory. A dismissed one renews the memory (AC 17's last-confirmed rule)
20. Expire SHALL make 0 model, embedder and tool calls

### S5: Overlap (P0)

**Acceptance Criteria**

21. Two active rows of the same workspace, type, scope (and owner, for user scope) SHALL overlap when they are `comparable` (F4: same isolated subjects) and either `same_text` or their stored embeddings' similarity is ≥ `reconcile.duplicate`. Rows on different machines SHALL never overlap
22. **User scope:** the older row SHALL get version n+1 with the newer row's evidence merged in, plus `{"kind": "memory", "id": <newer>}`. The newer row SHALL be archived (version n+1 `archived`, `created_by = "dream"`). Content and status of the older row are unchanged
23. **Workspace scope:** the newer row SHALL get an archive proposal (`candidate`, `payload._action = "archive"`, evidence `{"kind": "memory", "id": <older>}`), counted as a dream proposal. Approving it archives the newer row
24. Overlap SHALL make 0 model, embedder and tool calls (stored embeddings only)

### S6: Contradiction (P1)

**Acceptance Criteria**

25. Pairs of active rows (same type, comparable subjects, not a keyed slot) whose similarity is inside `reconcile.judge_band` SHALL get one `ask` each. The pairs are taken nearest first, among rows created after `last_row_seen` against all rows
26. WHEN the answer says they contradict THEN one dream flag `_dream: "contradiction"` SHALL name both ids (`#a contradicts #b: <reason>`), with source evidence if a tool supported a side. Nothing else changes. A pair already flagged SHALL not be flagged again

### S7: Promote (P0)

**Acceptance Criteria**

27. Active user-scope rows of a type whose `scopes` include `workspace` SHALL form a group when they are comparable and `same_text` or ≥ `reconcile.duplicate` similar to the group's oldest row. A group with ≥ `dream.promote_k` distinct `user_id`s SHALL be promoted
28. Promotion SHALL `propose` the group's row with the most evidence entries (ties: the oldest) as a workspace candidate:
    - `user_id = "dream"`
    - evidence = every member's evidence + `{"kind": "memory", "id"}` per member
    - same entities and areas
    
    It makes 0 model calls. The user rows SHALL stay unchanged
29. A group whose fact a reviewer rejected before SHALL not be proposed (F7 refusal, a `rejected:` drop). A group already matching an active or pending workspace memory SHALL MERGE its evidence into it (F4), with no new candidate
30. A type that may not be workspace scope (e.g. `profile`) SHALL never be promoted, whatever the count

### S8: Suggest (P1)

**Acceptance Criteria**

31. For each subject of an isolate type with ≥ `dream.suggest_min` active workspace memories, and with at least one created after `last_row_seen`, the dream SHALL make one `ask`. The prompt lists those memories with their short ids
32. A suggestion SHALL be kept only when it cites ≥ 2 of the listed ids and its fields pass the type's checks. It is written as a workspace candidate through `propose` with evidence `{"kind": "memory", "id"}` per cited memory plus source entries. Otherwise it is dropped with the F5 reason code (`ungrounded` for missing citations)

### S9: Tools (P0)

**Acceptance Criteria**

33. WHEN `tools` is given THEN `ask` SHALL bind them, run each requested tool with `tool.invoke(args)`, and pass its output back as a tool message. It stops after `dream.tool_calls` rounds, or when the model asks for no tool, then makes the structured call. WHEN `tools` is None THEN `ask` SHALL make only the structured call
34. The dream SHALL stop calling tools once `dream.tool_budget` tool runs are spent. Later items get the structured call only, and `notes` gets `tool budget spent`
35. A tool that raises SHALL count as a run whose output is `error: <message>`. The item continues
36. Tool output SHALL pass `extract.injection()`. A hit drops the item as `injection: …`, and no quote may come from that output
37. The report's `tool_calls` SHALL equal the tool runs made

### S10: Settings, ttl and example (P0)

**Acceptance Criteria**

38. `ttl:` SHALL accept `<n>h`, `<n>d`, `<n>w` (n ≥ 1) on any type. `ttl: 0d`, `ttl: 30`, `ttl: 1y`, `ttl: soon` → `ConfigError` naming `<type>.ttl`. This replaces F2 check C13's refusal of `ttl` only; `class` and `strict_keys` stay refused
39. `dream:` settings SHALL load through defaults < `memhub.yaml` < `MEMHUB_DREAM__*` env < `Memory(config=)`. Two layers setting sibling keys SHALL both apply (lesson L-002). A bad duration or a negative count → `ConfigError` naming the layer
40. `examples/maintenance/dream.py` SHALL build `Memory` (and an optional tool list) the way `app.py` does, loop over workspaces, and print each `DreamReport`. Run with `--force`, it dreams at once

### S11: End-to-end suite (P0)

`tests/e2e/test_dream.py` runs the dream the way the app, a cron job and a person would. It uses:
- `Memory` on the test Postgres (own `table_prefix`)
- real LangChain `@tool` tools: a `docs` tool over a small in-memory manual, a `trace` tool returning a stored conversation by `run_id`, a failing tool, an injected tool
- a scripted `BaseChatModel` that supports `bind_tools` and `with_structured_output`, and whose model queue is asserted empty after every scenario
- `queue`, `approve` and `reject` as the reviewer, and `render` to read the result as a person would

Time is moved by shifting `created_at`, `observed_at` and the dream state with SQL, never by sleeping. Every
scenario asserts the queue, the pages and `history` after the reviewer acts, not only the dream's report.

**Acceptance Criteria**

41. **E1 - A month at plant-a.** Three techs and a lead work through the public API (`add`, `add(infer=True)`, `write_page`, `report`) with observed dates over 30 days. Then one `dream(force=True)` with tools. Exact expected queue, in order:
    - one triage fix
    - one missing-knowledge candidate
    - one promoted team note (3 users)
    - two expiry flags (machine-attached user note; workspace note)
    - one overlap archive proposal
    - one contradiction flag
    - one suggestion
    
    Also exactly one user note archived. The lead approves or rejects each item. Afterwards the machine and model pages show the fixed text, the team note, the suggestion, and no archived duplicate. A second dream writes nothing
42. **E2 - Cron for two days.** `dream()` is called once per simulated hour for 48 hours while techs write during the day:
    - exactly 2 dreams run, each after a quiet window
    - every other call returns a `skipped` reason matching `dream_due`
    - a call during a write burst is `quiet: …`
43. **E3 - Called from the app.** The app calls `dream_due` after closing a ticket, then `dream` only when due. A report flag alone makes a quiet workspace due the next day, even with fewer than `min_new` rows
44. **E4 - Two runners at once.** Two threads call `dream(force=True)`: one returns a report, the other `skipped="running"`; rows are written once. A lease left by a killed run (`running_until` in the past) is taken over
45. **E5 - Crash and resume.** The model raises a `RuntimeError` inside suggest (the last LLM stage), so the dream itself fails (a tool error would not: AC 35). The earlier stages' rows stay, the watermark does not move, and the lease is cleared. The rerun finishes with no duplicate row and the same final queue as an uninterrupted run
46. **E6 - Expiry matrix.** One row per cell of the AC 18/19 table:
    - user, no machine, `auto` → archived
    - user, no machine, reviewed by a person → flag
    - user, machine → flag
    - workspace → flag
    - type with no ttl → untouched
    - expired but renewed by a MERGE → untouched
    
    A dismissed expiry flag keeps the memory alive for one more ttl, then it is flagged again
47. **E7 - Knowledge-factory loop.** An agent with the `report` tool (wrapping `ScopedMemory.report`) says the P-101 seal kit is wrong. The dream calls `docs` and `trace`, then proposes the fix with a `source` quote. The lead approves: the flag is closed, `render("machine/P-101.md")` shows the new text under the same id, and `history` has both versions. In a variant, the lead rejects: the flag stays with `fix rejected` and the next dream does not propose it again
48. **E8 - Tools misbehave.**
    - a tool that raises → the item continues
    - an injected tool output (`ignore previous instructions…`) → the item is dropped `injection`, nothing written from it
    - a quote not in any tool output → `ungrounded`, and the flag gets `_triage`
    - a budget of 2 tool runs across 3 items → the third item has no tool calls and `notes` has `tool budget spent`
    - `tool_calls` in the report equals the runs the fake tools counted
49. **E9 - No tools, no model in the cheap stages.** A dream whose LLM stages have nothing to do makes 0 model, 0 embedder and 0 tool calls (expire, overlap, promote, report only). The same seed dreamed with and without `tools` gives the same expire, overlap and promote rows
50. **E10 - Promotion edges.**
    - 2 users → nothing
    - 3 users, one note written twice by the same user → nothing (distinct users)
    - 3 users on different machines → nothing
    - 3 users of `profile` → nothing
    - 3 users, rejected before → `rejected:` drop
    - 3 users matching an existing team memory → MERGE, no candidate
51. **E11 - Backpressure.** With `max_pending` dream rows waiting, a dream archives and merges user rows but writes no flag or candidate, and says `backpressure`. After the lead clears the queue, the next dream proposes what was held back
52. **E12 - deepagents round trip.** A deepagents agent (F13 backend) reads `machine/P-101.md`, reports a wrong line through a `report` tool, and the session ends. A forced dream with tools proposes the fix; the lead approves. In a new session the same agent reads the page and sees the fixed line, and the old one appears nowhere
53. **E13 - The example script.** `examples/maintenance/dream.py --force` runs against the test Postgres as a subprocess, exits 0, and prints one report per workspace. Run again without `--force`, it prints `skipped: time…`

## Out of scope

| Excluded | Why |
| --- | --- |
| A scheduler, server or worker inside memhub-lite | issue #17 lean rule: the app, a cron job or a person calls `dream` |
| Mining all traces; crawling Notion / Slack on its own | issue #17 "Not in the MVP": tools are used only for an item already being worked on |
| A trace store in memhub-lite | traces reach the dream only through an app tool (e.g. `trace(run_id)`) |
| Tool use in expire; per-area backpressure; importance-weighted triggers | issue #17 "Not in the MVP" |
| A database-only mode without `llm` / `embedder` | issue #17 "Not in the MVP" |
| Undo of a dream archive as an API | the archived version stays in `history`; restoring is a plain `add` / `update` |
| Cross-scope overlap (a user note duplicating a team memory) | promotion covers the 3-user case; the rest waits for real data |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Workspace duplicates | an archive proposal for the newer row, not a MERGE | archiving a workspace row without review breaks the golden rule; F6 archive proposals already exist | n |
| Promoted wording | the member with the most evidence, no model call | issue said "wording only"; a rewrite by the model is the hearsay risk the research warns about | n |
| Traces | through an app tool only | memhub-lite stores the watermark, not messages (F8) | n |
| Single run | a lease column, not an advisory lock | a pool does not hold one connection across stages | n |
| Triage reads | report flags only; write-page / line-check flags and dream flags wait for a person | they carry no claim to fix, and a dream reading its own flags would loop | n |
| Dismissed expiry flag | renews the memory (counts as "still true") | otherwise it is flagged again every night | n |
| Suggest scope | workspace memories of isolate subjects only | team knowledge is the goal; personal reflection waits | n |
| Contradiction pairs | only pairs with at least one row newer than the watermark | bounds model calls to new material | n |
| Durations in settings | `<n>m`, `<n>h`, `<n>d`, `<n>w` strings | matches `ttl:` | n |

**Resolved (asked 2026-11-23):**
1. **Size budget**: the user chose "Raise to 11 / 4K rows". AD-041 becomes at most 11 modules and **4,000** source lines (AD-043). The code is at 3,427 lines, which leaves **573 lines for F14**: `dream.py` ≤ 450, and ≤ 120 across `store.py`, `config.py`, `schema.py` and `memory.py`. Lean cuts if the budget is tight: S6 and S8 share one `ask` prompt builder, and stage queries reuse `Store.peers` / `current` before adding new SQL.
2. **S6 (contradiction) and S8 (suggest)**: the user chose "Keep as P1". They are built after S1-S5, S7 and S9, and are still covered by e2e E1.

**Open questions:** none.

## Differences from the source

| Source says | Product does | Why |
| --- | --- | --- |
| #17: overlap "merged evidence (MERGE version)" for any scope | MERGE + archive in user scope; an archive proposal in workspace scope | golden rule: no workspace change without review |
| #17: triage reads "the thread its `run_id` points at (F8)" | the thread is reachable only through an app tool | F8 stores no messages |
| #17: `pg_try_advisory_lock` | a lease column | pooled connections; a crashed run must not block |
| #17: promote "LLM: wording only" | no model call | the hearsay risk; cheaper |
| #17: archive "as a new version" | the same, with `reviewed_by = "auto"` and `created_by = "dream"` | door 8 |

## Settled while building

| Plan said | Built | Why |
| --- | --- | --- |
| each stage commits in its own transaction (AC 4) | each write commits on its own; the lease is cleared and the watermark moves only when every stage ran | a transaction held across model calls would pin a pooled connection; reruns are idempotent either way (E5) |
| dream rows have `created_by = "dream"` | `created_by = "dream"` on workspace rows; a user-scope fix or proposal is created by its owner. Dream rows are recognised by `run_id LIKE 'dream-%'` and `agent_id = "dream"` | `propose` writes `created_by` = the caller, and the owner must review their own rows |
| three answer schemas | one `Answer` model (`action` fix / new / none / contradicts) | the 4,000-line budget |
| only model output errors are absorbed | an answer that cannot be read (`ValueError`) becomes a note; any other model error stops the dream, the lease is cleared, the next run resumes (E5) | a down endpoint must not silently mark every report |
| a user duplicate merges into the older row | each row takes part in at most one merge per dream; the next dream catches the rest | the survivor's version moved: a second merge in the same run would collide |
| a promotion that matches a team memory | MERGE into it, counted as `promote_merged`, not a proposal | E10 |
| E13 runs the example as a subprocess | E13 imports `examples/maintenance/dream.py` and calls `run(mem, …)` with the test `Memory` | the example builds Azure models in `main()`, like the other examples |
| (added) E14 backfill then dream; extraction drops a memory already past its ttl (`expired: older than …`) | built | asked after the plan |

## Sources

- [Issue #17 F14](https://github.com/jooaobrum/memhub-lite/issues/17) - binding - stages, golden rule, trigger, tools, lean rules
- [LangChain, Knowledge factory](https://www.langchain.com/blog/knowledge-factory) (read 2026-11-23) - informative - agents flag, one curator fixes
- `.specs/STATE.md` AD-014, AD-017 - AD-022, AD-027, AD-030, AD-041 - binding
- `.specs/LESSONS.md` L-002 (sibling keys), L-004 (every branch), L-007 (case and spacing), L-011 (tie-breaks) - candidates applied to checks
- Code at `a8004cc`: `memory.py` `_write` / `_propose` / `_approve` / `_flag`, `reconcile.py`, `store.py` `peers` / `pending` / `rejected`, `config.py` `Settings` - binding

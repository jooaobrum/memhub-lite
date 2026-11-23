# F8: MLflow backfill

**Approved**: 2026-11-23 - user: "go ahead" after the plan listed its open questions with recommended answers; every recommended answer is taken. Other decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

After F5, `add(messages, infer=True)` extracts a conversation, but sending the same conversation twice
extracts it twice: a second model call per slice, MERGE versions on every kept memory, and new memories
wherever the model words a candidate differently. A team cannot backfill months of past agent sessions
from MLflow, rerun the job after a crash, or push a growing chat after every turn without paying and
writing again. The evidence is issue #8, PRD L18 ("each message is extracted once ... re-running a
backfill writes nothing new"), the Data model's `{p}_runs` table and integration example 5.

When this ships, `add(messages, infer=True, thread_id=...)` skips the messages a thread already sent
(per-thread watermark, `thread_id` defaulting to `run_id`), and `examples/maintenance/backfill_mlflow.py`
loads past MLflow sessions oldest first, keeps their trace dates and ids, and writes nothing on a second
run.

## Shape

This adds the watermark half of full memhub's `pipeline/ingest.py` (thread state, skip seen messages)
as a `{p}_runs` table in `store.py` and a few lines in `Memory._learn`; message ids already are content
hashes (F5 door 1). No `mlflow` import anywhere in `src/` (issue #8 lean rule). The skip rule is a pure
function over message ids, reached by pytest with plain data; the table and the example are reached
through `Memory` with fake models on the real Postgres fixture.

1. app / backfill -> `Memory.add(messages, infer=True, thread_id=None, entities, evidence)` - `thread_id`
   defaults to `run_id`; checked before any SQL or model call
2. `Store.watermark(workspace_id, thread_id)` (new) - the thread's `last_message_id` and message count, or none
3. `extract.unseen(msgs, last_id, count)` (new) - the messages after the watermark
4. `Memory._learn` (exists) - slices, extract, ground, reconcile, write; only the unseen messages
5. `Store.advance(...)` (new) - after the slices: the watermark moves to the last unseen message, counts added
6. `Memory` -> app: `WriteResult`; nothing unseen → no model call, no write, empty result

```mermaid
sequenceDiagram
    participant B as backfill_mlflow.py
    participant C as MLflow client (app's)
    participant M as Memory
    participant S as Store
    participant L as llm (chat model)
    B->>C: search_traces(oldest first), group by session
    loop each session
        B->>M: add(messages, infer=True, thread_id=session, evidence=trace ids)
        M->>S: watermark(workspace, thread)
        M->>M: unseen messages only
        alt nothing new
            M-->>B: WriteResult(events=[], dropped=[])
        else new messages
            M->>L: extract per slice (F5)
            M->>S: reconcile + write (F4, F6 routing)
            M->>S: advance watermark
            M-->>B: WriteResult(events, dropped)
        end
    end
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | `add(..., infer=True)` stops being stateless: a thread's messages are extracted once (L18) |
| stored data | schema version 3: table `{p}_runs (workspace_id, thread_id, last_message_id, message_count, run_id, started_at, updated_at, counts jsonb, PRIMARY KEY (workspace_id, thread_id))`; created on upgrade, no row change |
| API | new keyword `thread_id=None` on `add` (`Memory` and `ScopedMemory`) |
| readers | F9 pilot backfill; #13 sends a growing graph state each turn (with `run_id` = thread id) and gets only the new turns extracted |

## Surface

None - no HTTP route. `thread_id=`, the `{p}_runs` shape and the skip rule are consumed outside, so they
are pinned as Landing doors.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. `thread_id` | `add(..., infer=True, thread_id: str \| None = None)`; None → `run_id`; non-blank text; with `infer=False` → `ValidationError` | a required `thread_id`: every F5 caller would change |
| 2. `{p}_runs` | columns above; one row per (workspace, thread); `counts = {"messages": n, "events": n, "dropped": n}` summed over calls | a list of seen message ids: grows with the thread; PRD names a single `last_message_id` |
| 3. Skip rule | IF the thread has a watermark and the message at position `message_count - 1` has id `last_message_id` THEN only messages after it are new; ELSE IF `last_message_id` occurs in the list THEN the messages after its last occurrence; ELSE all messages (the thread was rewritten) | always "after the last occurrence": a repeated "ok" without timestamps would skip real new turns |
| 4. Example | `examples/maintenance/backfill_mlflow.py`: `run(mem, client, experiment_name, *, workspace_id="plant-a")` (plus `sessions()` and `messages_of()`; user from `mlflow.trace.user`, subject from the `machine_id` tag) over any object with MLflow's `search_traces` / `get_experiment_by_name`; one `add` per session, `thread_id = run_id = session`, `evidence = [{"kind": "mlflow_trace", "id": trace_id}]`, message `timestamp` = trace `request_time` | importing `mlflow` in a test: issue #8 lean rule, no network |

- Nothing else in this change is hard to reverse

## Criteria

### S1: A thread is extracted once (P0)

1. WHEN the same messages are added twice with `infer=True` on the same thread THEN the second call SHALL make no model call, no embed call and no write, and return `WriteResult(events=[], dropped=[])`
2. WHEN a thread grows (the first k messages again, plus new ones) THEN only the new messages SHALL be extracted (the prompt holds only their ids), and the watermark SHALL move to the last message
   - 6 turns, then the same 6 plus 2 → one model call whose prompt lists 2 messages
3. The skip rule SHALL follow door 3 on every branch: watermark at its position; found elsewhere (the list was cut at the front); not found (all extracted again) (L-004)
   - a thread of `["ok", "ok"]` without timestamps (same id twice), then `["ok", "ok", "ok"]` → the third `ok` alone is new (strong case for the position check)
4. `thread_id` SHALL default to `run_id`; two threads in one run SHALL keep separate watermarks; the same `thread_id` in two workspaces SHALL be two threads
5. IF `thread_id` is blank or not text, or given with `infer=False` THEN `ValidationError` before any SQL or model call

### S2: Watermark bookkeeping (P1)

6. WHEN a call extracts new messages THEN `{p}_runs` SHALL hold the thread's `last_message_id`, `message_count`, the call's `run_id`, `started_at` from the first call, and `counts` summed over calls
7. WHEN a slice's output cannot be read twice (`bad_output`, F5) THEN the watermark SHALL still move past it, and its `dropped` reason SHALL name the message positions not extracted
8. IF a write raises during a call THEN the watermark SHALL not move, so the next call extracts the same messages again

### S3: Schema version 3 (P0)

9. WHEN `Memory(...)` opens tables at schema version 2 (or 1) THEN it SHALL create `{p}_runs` and set the version to 3, rows unchanged; a version 4 table is refused

### S4: Backfill example (P0)

10. The repository SHALL contain `examples/maintenance/backfill_mlflow.py` (door 4). WHEN it runs over a fake client holding 20 sessions (2-4 traces each, `machine_id`, user tags) into a test `table_prefix` with fake models THEN every session SHALL be extracted, oldest first
11. Each memory written SHALL have `observed_at` equal to its newest quoted trace time (L19) and evidence holding its sessions' `mlflow_trace` ids
12. WHEN the example runs a second time THEN it SHALL make no model call, and every memory's `history` SHALL be unchanged (no new row in `{p}_memory`)

## Out of scope

| Excluded | Why |
| --- | --- |
| `mlflow` in `src/` or in dev dependencies | issue #8 lean rule; the example is duck-typed and tested with a fake client |
| Other sources (JSONL, SQL, Claude Code) | full memhub `sources/`, removed (PRD "Removed with no replacement") |
| Locking a thread against two concurrent calls | lean: the second call may extract the same messages; reconcile merges duplicates |
| Extracting new messages with the earlier turns as context | lean: one rule, "each message is extracted once" (L18); revisit if quality needs it |
| Running a backfill against Azure | F9 |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Watermark key | (workspace_id, thread_id) | a thread id is the app's; two workspaces may reuse one | n |
| Earlier turns as context | not sent to the model | L18 "each message is extracted once"; F5 slices already cut context | n |
| `bad_output` slice | watermark moves past it, reported in `dropped` | "a second run writes nothing" must hold; the drop tells the app what to resend | n |
| Failed write | watermark does not move | lose nothing on a crash; reconcile absorbs the repeat | n |
| Schema | version 3, after F6's version 2 | F6 and F8 run in parallel per the PRD order; separate version steps never collide | n |
| Fake MLflow client | duck-typed object with `search_traces(locations=, order_by=, page_token=)` pages and trace `info` / `data` as in the PRD example | the PRD script is the contract | n |

**Open questions** (one-way doors, recommended answer first):
- Door 3: is the position check plus last occurrence the right rule (recommended), or should the watermark keep every message id it saw?
- Should new messages be extracted with the earlier turns as read-only context? Recommended: no for now. Yes costs tokens and needs a "context, not quotable" rule in ground.

## Sources

- [Issue #8 F8: MLflow backfill](https://github.com/jooaobrum/memhub-lite/issues/8) - binding - "Done when", lean rule
- [memhub-lite PRD / TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH) (read 2026-11-23) - binding - L18, L19, Data model `{p}_runs`, integration example 5
- `.specs/features/learn-from-conversation/plan.md` door 1 (message ids) - binding
- full memhub `main` (`pipeline/ingest.py`, `sources/mlflow.py`) - non-binding - code to cut down

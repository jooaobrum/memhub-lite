# E2E report: memhub-lite (origin/main `afe852b` + the fixes below, 2026-11-23)

**Result after the fixes: 137 scenarios, 134 passed, 3 open findings pinned (strict `xfail`: F-2, F-5, F-13), 0
unexpected failures.** Live layer on OpenAI, plain `ChatOpenAI` passed as is. The existing suite (`tests/`, 623 tests)
passes; the size budget was raised to 4,200 source lines (AD-050; the source is 4,146).

| Phase | Scenarios | Passed | Open findings |
| --- | --- | --- | --- |
| 1 Config (every layer, key, refusal, effect) | 45 | 45 | - |
| 2 Index middleware (deep agent) | 8 | 8 | - |
| 3 Teams and conversations (keywords, then embeddings) | 20 | 19 | F-2 |
| 4 Memory behaviour | 27 | 26 | F-13 |
| 5 Dream | 18 | 17 | F-5 |
| 6 Backfill (MLflow example) | 7 | 7 | - |
| 7 Live OpenAI | 12 | 12 | - |

How to run and the scenario catalog: [README.md](README.md). Per-scenario outcome and recorded facts:
`results/results.json`.

## Fixed (decisions AD-044 to AD-049 in `.specs/STATE.md`)

| ID | Fix | Proof |
| --- | --- | --- |
| F-6 | Structured output is asked by function calling (`extract.structured`); a plain `ChatOpenAI` / `AzureChatOpenAI` works as is | L00: learns from a chat, saves a page line |
| F-8 | Types listed as memory.md declares them (`steps: list[{cause: str, action: str}]`), never JSON Schema with an unseen `$ref`; undeclared entity types are left off instead of dropping the memory; message dates shown | L00c: a solved fix is learned; L01 |
| F-7 | Quotes required in the schema (tolerated when absent: the check drops what lacks them); a quote under a mis-copied id is grounded by its words | L00b: gpt-4o-mini and gpt-6-luna learn 6-7 memories from a 10-turn chat with no drop |
| F-10 | The dream's answer schema requires quotes | L05: triage works with gpt-4.1-mini, gpt-4.1, gpt-4o |
| F-1 | Reconcile is time-ordered: an UPDATE observed before the stored version is dropped as `stale` | B07 |
| F-9 | A hedged quote is never team memory: dropped as `guess` (conversation), a flag (team page); `[inferred]` in personal memory, never promoted | T15, P11, seen live in L01 |
| F-3 | Keyword max_df applies only over at least 20 searchable rows | T07b, T08b |
| F-4 | Every memory has an `owner` (schema v5, back-filled), kept on every version, `(date) @owner` on team pages; a dream proposal is owned by its approver; one advisory lock per reconcile slot | T14, P10, `tests/test_store.py::test_version_4_tables_gain_owner` |
| gpt-5.6-luna | Its Chat Completions endpoint refuses function tools with reasoning (HTTP 400): memhub retries through the Responses API on a copy of the model (AD-051); a field the model adds that the type does not declare is left off | L00b, L00d, L05 with a plain `ChatOpenAI(model="gpt-5.6-luna")`; L04 with the agent on gpt-5.6-luna (`use_responses_api=True`, app side) |

Open, not in the fix list: F-2 (who confirmed a merge), F-5 (dream compares team rows of one author only), F-13 (a
line on the wrong machine's page), F-11, F-12. The table below is the original audit.

## Findings

| ID | Severity | What happens | Where it shows | Pinned by |
| --- | --- | --- | --- | --- |
| F-6 | **Critical** | `ChatOpenAI` / `AzureChatOpenAI` passed as is: since langchain-openai 0.3 `with_structured_output` defaults to OpenAI strict `json_schema`, which refuses `Extraction`, `LineAnswer` and `Answer` (free-form `fields: dict` without `additionalProperties: false`). `add(infer=True)` returns only `bad_output` drops, every page line is `refused: memory check failed`, and every dream answer is unreadable. Only `Verdict` works. | `memory.py` / `extract.py` / `dream.py`: `llm.with_structured_output(schema)` | L00 (asserts the failure) |
| F-8 | **High** | The extraction prompt prints each type as raw JSON Schema. A `list[{...}]` field is a `$ref` to `$defs` the prompt never includes, so `fix.steps` comes back malformed (`invalid_fields: fix: steps.0 ...`). No `fix`, the example's central type, was learned from a conversation with gpt-4o-mini, gpt-4.1-mini, gpt-4.1 or gpt-4o. | `extract._types` | L00c |
| F-7 | **High** | `quotes` (Candidate) and `quotes` (dream Answer) are optional with default `[]`; under function calling gpt-4o-mini leaves them out, so every candidate is `ungrounded` and every line answer lacks `quote` (unreadable). Model floor observed: gpt-4.1-mini for extraction and line checks. | `extract.Candidate`, `extract.LineMemory`, `dream.Answer` | L00b |
| F-1 | **High** | Reconcile has no time order: `observed_at` is stored but never compared. A session backfilled after a newer one, or a rewritten thread replayed, puts the older value back over the newer one (`seal: SK-22` → `SK-20`). | `reconcile.decide` (keyed slot UPDATE) | B07, T02 |
| F-9 | **High** | Grounding checks only that the quote appears in a user message, not that the user asserted it. "I guess P-102 lubricant could be ISO VG 68" became an **active** team fact, `lubricant: ISO VG 68` (gpt-4.1-mini, live). `machine_fact` has `review: false`, so nothing stopped it. | `extract.ground` | T15 (deterministic), seen in L01 |
| F-13 | **High** | A page line takes its machine from the page path only. The line check confirms the user said the words, but not that they are about that page's machine, so a line an agent writes on the wrong page is saved as an active fact of the wrong machine. Seen live: "C-201 seal is Flowserve SK-24" saved on P-101, and on `general.md`, when the agent picked the wrong page. | `Memory._write_page` / `extract.check_line` (subjects from the path, AD-038) | P09 (deterministic), seen in L04 |
| F-3 | Medium | The keyword leg drops a keyword held by more than 50% of the rows it searches, counted after visibility and filters. A small workspace, a filtered search or a widen tier with one or two matching rows finds nothing by keyword (3 rows, 2 with "E47": `search("E47")` → `[]`). Keyword-only setups (no semantic embedder) lose exact codes. | `search.keyword_rank` (`MAX_DF`) | T07b, T08b |
| F-4 | Medium | No lock or unique key on a keyed slot: two technicians adding the same fact at the same moment both see no peer and both ADD, leaving two memories for one slot. | `Memory._write` (read peers, then insert) | T14 |
| F-2 | Medium | Provenance lost on MERGE: message evidence is deduplicated by a hash of (role, text, timestamp), and the MERGE version copies the target's `run_id` / `user_id`. Three people confirming a fact leave one quote and no trace of who confirmed it (`merge_run_ids: [chat-ana, chat-ana, chat-ana]`). | `extract.messages` ids, `reconcile.merge_evidence`, `Memory._write` merge row | T05b |
| F-5 | Medium | The dream's overlap and contradiction stages compare team rows only when they have the same author (`_same` checks `user_id` for workspace rows too), so duplicates written by two people are never seen. | `dream._Dreamer._same` | D10b |
| F-10 | Medium | Dream triage with gpt-4.1-mini answers without `quotes`, so every fix is dropped (`ungrounded: no quote`). It works with gpt-4.1 and gpt-4o. The dream needs a stronger model than extraction. | `dream.Answer.quotes` optional | L05[gpt-4.1-mini] |
| F-11 | Low | A slice whose extraction fails twice (`bad_output`) is never retried: the thread watermark still moves past it. | `Memory._learn` → `store.advance` | T13 (asserts current behaviour) |
| F-12 | Low | Drop reason text prints a raw timedelta: `expired: older than 7 days, 0:00:00`. | `Memory._learn` | B01 / L06 facts |

Suggested direction (not applied):
- **F-6:** call `with_structured_output(schema, method="function_calling")`, or make the schemas strict-compatible
  (e.g. `fields` as a list of `{name, value}`).
- **F-7, F-10:** make the quotes required (`min_length=1`) and say so in the field description.
- **F-8:** render types in the prompt as plain field lists with nested definitions inlined.
- **F-1:** let reconcile keep the newer `observed_at` on a keyed slot.
- **F-13:** in the line check, refuse or flag a line whose quote names another isolated subject than the page's.
- **F-9:** route extracted facts of `review: false` types through review when the quote hedges, or always.
- **F-3:** apply the max_df rule only above a minimum row count.
- **F-4:** add a unique index or an advisory lock per slot.

## What was verified (highlights)

**Config:** every one of the 21 setting keys round-trips from memhub.yaml, `MEMHUB_*` env and the code dict. Precedence
defaults < yaml < env < code holds key by key with nested siblings merged. memory.md `review` sits above defaults and
is refused when yaml also sets it. 16 bad settings, 3 broken yaml/env cases and 10 bad memory.md files are refused
before any table exists. Each behavioural setting changes a real run, e.g. `segment_max_user_turns` 4/10/16 → 4/2/1
extraction calls for a 16-turn chat; `remember_context` 30 vs 4 → line saved vs flagged. `embedding_dim` 3072 (above
pgvector's HNSW limit) works.

**Index middleware** (`index_middleware.py`, a LangChain `AgentMiddleware` over `Memory.render`): the team and personal
`README.md` are rendered on every model call, never cached, so a page written in a turn is listed on the next call of
that turn. The agent picks the page from the index and reads it; fabB never sees fabA. Optional search hits give
recall with no tool call. With the database down the agent still answers ("memory unavailable"). Live: a gpt-4.1-mini
deep agent answered "P-101 is CR-32, E47 means contactor K1 failed" from memory, and saved "C-201 seal is Flowserve
SK-24" as an active team fact through the real line check (8/8 runs with gpt-4.1-mini and gpt-4.1 as the agent). The
index must say what each page holds: with only "read a machine's page", the agent never opened `general.md` and
answered "no information about E47". The middleware now states that `general.md` holds plant-wide knowledge.

**Conversations** (9 technicians x 16 turns, identical in both search modes):

| user index | profile | model fact | known issue | fix | note | fault code | seal | safety |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1st (ana, diego, gina) | ADD | ADD | PENDING | PENDING | ADD | PENDING | ADD | PENDING |
| 2nd (bruno, eva, hugo) | ADD | MERGE | MERGE | PENDING | ADD | MERGE | MERGE | MERGE |
| 3rd (carla, felix, ines) | ADD | MERGE | PENDING | PENDING | ADD | MERGE | UPDATE | MERGE |

Every user's five planted bad turns were dropped with the designed code: `require`, `injection`, `ungrounded`,
`unknown_key`, `assistant_only`. Also verified: P-101 of fabA vs fabB never crosses (get, history, search, pages,
queues); profiles and notes are private, machine facts shared; a lead's edit turns a later conflicting chat into a
CONFLICT that waits; a rejected fix cannot be re-proposed unless `user_requested`; `delete_all` erases only the
caller's personal rows in that fab.

**Search, keywords then embeddings:**

| Query (fabA) | Keywords only | Concept embeddings | Real OpenAI embeddings |
| --- | --- | --- | --- |
| `E47` | found (keyword) | found (both) | found |
| `strainer` | found | found (both) | - |
| `which pump is shaking?` → "vibrates above 3000 rpm" | **missed** | found (vector) | found (top 2) |
| `the pump is dripping` / `the compressor is dripping fluid` → "leaks at the shaft" | **missed** | found (vector) | found |
| `how do I stay safe during maintenance?` → "lock out the motor" | **missed** | - | found |
| `NK-80` (fabB's model) from fabA | not found | not found | - |

Exact tokens (codes, parts, machine ids) need only keywords; paraphrases need embeddings; `hybrid=False` with a
keyword-only embedder finds nothing. Small sets lose keywords entirely (F-3).

**Dream:** due reasons in sequence: `quiet: last write 0m ago` → `due: 24 new rows` → `time: next in 23h` →
`material: 0 new rows` → `due: 1 open reports`. A wrong-seal report was fixed from the docs tool, grounded in the
bulletin quote; the old value stayed until the lead approved, and the report closed. A rejected fix closes the report
for good; a missing-knowledge report becomes a candidate; injected tool output is dropped. A failing tool is an
answer, not a crash. The tool budget is respected. TTL: an unattached personal note is archived, attached or team
notes are flagged, and dismissing a flag restarts the clock. Overlap merges personal copies and proposes archiving a
team copy. Contradictions are flagged once. The note all 3 technicians kept was promoted once (not with
`promote_k=4`). A recurring failure mode produced one suggestion. Backpressure, lease and crash recovery work; a
fabA dream changes no fabB row and never writes an active team row. Live: triage works with gpt-4.1 and gpt-4o (F-10
for gpt-4.1-mini).

**Backfill** (`examples/maintenance/backfill_mlflow.run` with a paged fake `MlflowClient`): sessions are attributed
to their user (or `unknown`), memories keep the trace date (`observed_at` 40 days ago, shown on the page), evidence
points to the trace ids, and the `machine_id` tag becomes the entity. A second run writes nothing and calls no model.
A grown session extracts only the new trace. A 40-day-old note is dropped as `expired` (ttl 7d). The documented dry
run on a copy prefix matches the real run. Live with gpt-4.1-mini: the same results, and a rerun writes nothing.
Out-of-order sessions revert newer values (F-1).

## Limits of this run

- The deterministic layer's model follows rules written for these conversations. It proves memhub's pipeline, not a
  model's judgement; the live layer covers that, with assertions on behaviour, not wording.
- No Azure run: F-6 applies to `AzureChatOpenAI` by the same langchain-openai default, but it was observed on OpenAI.
- Live results can vary between runs (temperature 0). F-9 was seen live once, then pinned deterministically (T15).

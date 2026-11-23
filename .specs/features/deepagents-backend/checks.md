# F13: deepagents backend - checks

Mutations: 14
Build: `uv run ruff check src tests examples`; `uv run python -m compileall -q src`
Plan: `.specs/features/deepagents-backend/plan.md`

29 checks in 3 slices · 3 one-way doors · 0 open

## Checks

### S1 - Backend protocol and reading

**C1** - `ls /memories/` shows `team/` and `user/`; the team folder shows `README.md`, `general.md`, `machine/`, `model/`; `/memories/user/` shows only `anna/`. The README lists `- machine/P-101.md: 3 memories, last 2026-10-01` (the model line not counted), P-102, `model/CR-32.md`, `general.md`. `machine/P-101.md` starts `# Memory: P-101 (plant-7)`, has `model: CR-32 → model/CR-32.md` and the sections How to read, Machine fact, Known issue, Fix, `From model CR-32 (shared by 2 units)` in that order; `model/CR-32.md` shows `units: P-101, P-102`. bob's folder and plant-9 → `not found` (AC 1, AC 2, AC 7 S1)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s1_reading"`

**C2** - A user id with `..` or `/` and two templates naming the same path are refused; `messages_from=` is read for the quote check; a write outside a graph run reports `saved #…` on `path`, and the lines stay when `path` is rewritten (as `CompositeBackend` does); `download_files` returns the page bytes and `file_not_found` outside the folders; `write` / `edit` outside the caller's folders answer `not found` and write nothing (AC 1-AC 4)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_backend_folders_and_ids"`

**C3** - The backend imports only `Memory, NotFound, ValidationError` from `memhub_lite` and calls only `memory.render` / `memory.write_page`; no module of `src/memhub_lite` imports deepagents (AC 5)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_backend_uses_public_names_only"`

**C4** - `pyproject.toml`: the `deepagents` extra is exactly `deepagents>=0.7.41,<0.8`, the same pin is a dev dependency, and the runtime dependencies do not name it (Ships)
Proof: `uv run pytest tests/test_packaging.py -k "test_deepagents_extra"`

### S2 - memory.md

**C5** - The example memory.md declares types `safety, machine_fact, known_issue, fault_code, fix, profile, note` in that order, entities machine/model (isolate) and line/part (tag), no areas, `machine_fact` keys model, seal, bearing, coupling, motor, lubricant, location; the prompt lists the seven failure modes. `app.py`, `review.py` and `backfill_mlflow.py` run on it (AC 6)
Proof: `uv run pytest tests/test_project.py tests/test_example_app.py tests/test_example_review.py tests/test_backfill.py -k "maintenance or example or twenty"`

### S3 - e2e scenarios

**C6** - S2 personal: a note written on `user/anna/machine/P-101.md` → `saved #<id>: …`, `[said] "…"` on the next read, scope user, `agent_id deepagents`, `run_id` = the thread id; absent from the team page; bob's `user/bob/machine/P-101.md` → not found
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s2_personal_line"`

**C7** - S3 team waits: a known issue appended on P-101 → `pending review: …`, listed `- [pending] … Proposed <today>.`, not a memory line; `approve` → `[reviewed]` line and no pending section, queue empty
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s3_team_line_waits"`

**C8** - S4 no review: a `machine_fact` line → `saved #…: seal: Flowserve`, queue empty
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s4_no_review_saved_at_once"`

**C9** - S5 flag: a line nobody said → `flag: Team uses Amex for travel (no supporting quote)`, not a memory line, not in search; `approve` raises `a flag is not a memory: reject it to dismiss it`; `reject` empties the queue
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s5_flag"`

**C10** - S6 edits keep the id: a personal note edited with `edit_file` → `saved #<same id>` and the same id on the next read; a team known issue edited → `pending review: …`, versions (1 active, 2 candidate); after approve the same id shows the new text, versions (1 archived, 2 active)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s6_edits_keep_the_id"`

**C11** - S7 removals: a personal note removed → `archived #<id>`; a team known issue (one subject) removed → `pending review: archive #<id>`, still served; after approve gone, both versions archived
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s7_removals"`

**C12** - S8 guards: a changed id → `refused: line #deadbeef id changed` and the line still served; a header edit → `no change`; `README.md` and `area/x.md` writes → `pages are machine/<id>.md, model/<id>.md or general.md`; `delete` and `upload_files` refused; still 6 memories
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s8_guards"`

**C13** - S9 stale: a whole-file write after a change landed → `page changed since you read it: read it again`; the agent reads again (sees the new line) and the write saves
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s9_stale_write"`

**C14** - S10 grep/glob: `grep E47` (files) → exactly P-101 and P-102; content mode holds the fix line twice; `glob **/*.md` lists every page of both folders
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s10_grep_and_glob"`

**C15** - S11 rejected: a line a reviewer rejected before → `refused: a reviewer rejected this before`, queue empty
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s11_rejected_before"`

**C16** - S12 personal needs review: a `qualification` line → `pending review: I am qualified for HV work (needs review)`, listed pending, queued as Anna's user-scope candidate
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s12_personal_needs_review"`

**C17** - S13 `edit_file`: in one turn one line changed (`saved #<same id>`, tool result starts `Successfully replaced 1 instance(s)`) and one removed (`archived #<id>`); the final page has the new text under the old id and not the removed one
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s13_edit_file_change_and_remove_in_one_turn"`

**C18** - S14 shared memory: the seeded fix shows on P-101 and P-102 under the same id with `· also P-102` / `· also P-101`; edited on P-101 → `pending review: <exact content>`; after approve P-102 shows the new text under the same id; versions (1 archived, 2 active)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s14_shared_memory"`

**C19** - S15 widen: a fix on P-101, the same fix written on the new page `machine/P-107.md` → `pending review: widen #<id> to P-107`; after approve one fix memory, subjects P-101 + P-107, version 2, on both pages
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s15_widen_never_copy"`

**C20** - S16 remove from one machine: removing the shared fix on P-101 → `pending review: remove P-101 from #<id>`; after approve P-101 has no E47 line, P-102 shows the id, the memory is active; removing it on P-102 → `pending review: archive #<id>`; after approve `get` → NotFound
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s16_remove_from_one_machine"`

**C21** - S17 model lines: the CR-32 known issue under `## From model CR-32 (shared by 2 units)` on both machine pages; `units: P-101, P-102`; editing and removing it on P-101 → `refused: #<id> belongs to model/CR-32.md: edit it there`; editing it on the model page → `pending review: …`
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s17_model_lines"`

**C22** - S18 cause: a line on P-101 ending `· cause C-2` → pending; after approve `machine/C-2.md` shows it with `· affects P-101` and P-101 shows `· cause C-2`
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s18_cause"`

**C23** - S19 new machine page: `write_file machine/p_205.md` → `saved #…: location: line 3`; README lists `machine/P-205.md: 1 memory`, `ls machine/` lists `P-205.md`; a later write to `machine/P-205.md` lands on the same page (both lines on `# Memory: P-205`)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s19_new_machine_page"`

**C24** - S20 general: a plant-wide line on `general.md` → pending with no entities; after approve on `general.md` and on neither machine page
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_s20_general"`

### Appended after verification

**C25** - 120 personal notes on P-101 (a 120+ line page): `read_file` (default limit 100) shows `note 119`, the whole write back answers only `saved #…` (no `archived`), 121 notes stay (AC 1, AC 4; Verifier finding 1)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_long_page_read_whole_and_written_back"`

**C26** - A line only the agent said (its own AI message in the graph) → `flag: The team uses Amex for travel (no supporting quote)`: the graph's AI messages count as the assistant's (AC 3; Verifier finding 10)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_assistant_only_quote_from_the_graph_is_a_flag"`

**C27** - A user message sent as content blocks (text + image) is read for the quote check: the line saves (AC 3; Verifier finding 10)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_content_blocks_from_the_graph"`

**C28** - `grep E47` under `team/plant-7/machine` → P-101 and P-102, under `model` → nothing; `read_file offset=2 limit=1` starts at the page's third line; `max_count=1` → 1 match of 2 (AC 1; Verifier finding 10)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_grep_path_and_read_offset"`

**C29** - `edit(..., replace_all=True)` reports its real `occurrences` (1, then more than 1) and an unchanged result is `no change` (AC 1; Verifier finding 11)
Proof: `uv run pytest tests/e2e/test_deepagents_backend.py -k "test_edit_reports_occurrences"`
## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (3) | 1 constructor C2 · 2 paths C1 C2 C23 · 3 result lines C2 C6-C24 | - |
| protocol methods (9) | ls C1 C23 · read C1 · grep C14 · glob C14 · write C6 C12 · edit C10 C17 · download_files C2 · delete C12 · upload_files C12 | - |
| issue scenarios (20) | S1 C1 · S2 C6 · S3 C7 · S4 C8 · S5 C9 · S6 C10 · S7 C11 · S8 C12 · S9 C13 · S10 C14 · S11 C15 · S12 C16 · S13 C17 · S14 C18 · S15 C19 · S16 C20 · S17 C21 · S18 C22 · S19 C23 · S20 C24 | - |
| memory.md types (7) | safety C24 · machine_fact C8 C23 · known_issue C7 · fault_code C5 (declared, order) · fix C18 C19 · profile C1 (seed) · note C6 | - |

## Swept

- validation: C2 (ids, templates), C12 (non-page paths)
- failure modes: C13 (stale), C12 (refusals)
- idempotency: n/a - each write is diffed against the current page (F12)
- authorization: C1 (another user / plant not found), C6 (bob)
- concurrency: C13
- data lifecycle: C11, C20
- dependency failure: n/a - the line check failure is F12 C5
- state transitions: C7, C10, C11, C19, C20
- observability: n/a

## Handoff

- **Settled mid-build:** none
- **Dispatched:** Verifier (independent sub-agent) at `781b58a` - returned, findings closed at `f9508bd` (see verification.md)
- **Boundary:** C1-C24 at `65f0803`, C25-C29 at `f9508bd`
- **Abandoned:** none
- **Deviations:** the e2e reads with `read_file` and writes with `write_file` / `edit_file` exactly as issue #13 lists; F2-F8 type tests moved to a frozen copy of the old example memory.md (`tests/fixtures/maintenance_f2.md`); the example's own tests now expect `machine_fact` to save at once (`review: false`)

# F12: Write a page back - checks

Mutations: 20
Build: `uv run ruff check src tests examples`; `uv run python -m compileall -q src`
Plan: `.specs/features/write-page/plan.md`

36 checks in 7 slices · 7 one-way doors · 0 open

## Checks

### S1 - New lines

**C1** - A new line the user said on `machine/P-101.md` (team, `note`, `review: false`) → `saved #<8 hex>: <content>`, one active row with entities `[P-101]`, `agent_id = "deepagents"` (or the caller's `bot-7`), `reviewed_by = "auto"`, evidence `{kind: message, quote, role: user, run_id: ticket-881}`, `observed_at` = the message timestamp, one model call; the next render shows it (AC 1, AC 5)
Proof: `uv run pytest tests/test_write_page.py -k "test_new_line_saved or test_new_line_agent_id_given"`

**C2** - A `known_issue` line (project rule `workspace`) on the team page → `pending review: <content>`, a candidate with no reviewer, listed under Pending review, not a memory line (AC 1)
Proof: `uv run pytest tests/test_write_page.py -k "test_new_line_pending_team"`

**C3** - `remark` (no type `review`) saves in the personal folder and waits in the team folder; `qualification` (`review: true`, user) waits with `pending review: I am qualified for HV work (needs review)` (AC 1)
Proof: `uv run pytest tests/test_write_page.py -k "test_review_rule_personal_and_team"`

**C4** - Nobody said it (`memory: null`), only the assistant said it, the quote is nowhere, and a window with no user message (no model call) each give `flag: Team uses Amex for travel (no supporting quote)`: one `flag` row (its id on `PageChange.memory_id`) of the first type the folder may hold (`safety` team, `note` personal), the line's subjects, evidence `{kind: run}`; not in search; listed as `[flag]` (AC 2)
Proof: `uv run pytest tests/test_write_page.py -k "test_flag_when_nobody_said_it or test_flag_type_in_personal_folder"`

**C5** - A `require` failure → `refused: require: …`, an injected line → `refused: injection: …`, two unreadable answers → `refused: memory check failed, try again`; nothing written (AC 2)
Proof: `uv run pytest tests/test_write_page.py -k "test_refusals_from_the_check"`

**C6** - A line whose kept memory equals a rejected one (case and spacing differ) → `refused: a reviewer rejected this before`, nothing written (AC 3)
Proof: `uv run pytest tests/test_write_page.py -k "test_rejected_repeat_refused"`

**C7** - Lines repeating an active line (case and spacing differ) and a pending row of the page → `no change`, 0 model calls (AC 4)
Proof: `uv run pytest tests/test_write_page.py -k "test_known_line_changes_nothing"`

### S2 - Widen

**C8** - A `note` on P-101 (with a `part` tag), the same content written on `machine/p_107.md` (case and spacing differ) → `widened #<id>: also P-107`; one memory: v1 archived, v2 active with `[P-101, part c_1, P-107]`, the quote appended; both pages show the id. A line on P-107 ending `· also P-101` adds only P-107, once (AC 6)
Proof: `uv run pytest tests/test_write_page.py -k "test_widen_saved"`

**C9** - A `fix` (review) on P-101, same fix appended on P-107's page → `pending review: widen #<id> to P-107`, v2 candidate, v1 active, not on P-107 yet; after `approve` one fix memory (2 rows), v2 active with P-101 + P-107, on both pages (AC 6)
Proof: `uv run pytest tests/test_write_page.py -k "test_widen_pending_then_approved"`

**C10** - The same content of another type is not widened: a new memory (AC 6)
Proof: `uv run pytest tests/test_write_page.py -k "test_widen_needs_same_type"`

### S3 - Edits and suffixes

**C11** - Editing `seal: John Crane` → `seal: Flowserve` on P-101 (memory on P-101 + P-102) → `saved #<same id>: seal: Flowserve`; v2 active keeps `key: seal` although the model answered `key: model`; one model call; P-102's page shows the new text under the same id; `history` has 2 versions (AC 7, AC 9)
Proof: `uv run pytest tests/test_write_page.py -k "test_edit_keeps_id_saved"`

**C12** - Editing a team `known_issue` → `pending review: …`, v2 candidate, v1 still served on P-102; after approve v1 archived, v2 shown on P-102 under the same id (AC 7, AC 9)
Proof: `uv run pytest tests/test_write_page.py -k "test_edit_team_waits_then_supersedes"`

**C13** - Editing a personal `qualification` line → `pending review: now qualified for HV (needs review)` (AC 7)
Proof: `uv run pytest tests/test_write_page.py -k "test_edit_personal_needs_review"`

**C14** - An edit nobody said → `flag: Trips on E99 (no supporting quote)`; the memory keeps only v1 (AC 7)
Proof: `uv run pytest tests/test_write_page.py -k "test_edit_nobody_said_is_flag"`

**C15** - Adding ` · cause C-2 · also p_102` → `saved #<id>: Coupling offset`, 0 model calls, v2 subjects C-2 (cause), P-101, P-102; C-2's page shows `· affects P-101, P-102`; dropping `· also P-102` takes P-102 off. A `known_issue` suffix change waits (v2 candidate). On a cause page, `· affects P-101, P-109` adds P-109 and C-2 stays a cause (AC 8)
Proof: `uv run pytest tests/test_write_page.py -k "test_suffix_change or test_suffix_on_a_cause_page"`

### S4 - Removals

**C16** - Removing a shared note (P-101 + P-102 + a part tag) on P-101 → `removed P-101 from #<id>`, v2 active `[P-102, part]`, P-102 still shows it; removing it on P-102 → `archived #<id>`. A shared `known_issue` → `pending review: remove P-101 from #<id>`, still served on P-101; after approve v2 active with P-102 only, P-101's page gone (AC 10, AC 11)
Proof: `uv run pytest tests/test_write_page.py -k "test_remove_from_one_subject"`

**C17** - Removing a `known_issue` with one subject → `pending review: archive #<id>` (payload `_action: archive`), approve archives it; removing a line on `general.md` → `archived #<id>`, the other general memory stays (AC 11)
Proof: `uv run pytest tests/test_write_page.py -k "test_remove_last_subject_waits_then_archived or test_remove_on_general_archives"`

### S5 - Guards

**C18** - Editing or removing the CR-32 known issue under `## From model CR-32` on P-101 → `refused: #<id> belongs to model/CR-32.md: edit it there`, 0 calls, nothing written; the unchanged page is `no change`; editing it on `model/CR-32.md` works (AC 12)
Proof: `uv run pytest tests/test_write_page.py -k "test_model_lines_refused_on_machine_page"`

**C19** - An invented id (with the text unchanged, or edited too) → `refused: line #deadbeef id changed`; an id written on two lines (edited or unchanged) → that refusal twice; 0 calls; the memories unchanged (a refused line is never read as a removal) (AC 13; Verifier finding 2)
Proof: `uv run pytest tests/test_write_page.py -k "test_id_changed_refused"`

**C20** - Editing the title, How-to-read, model link line and a pending line → `no change`; the page with deepagents' `@@ lines … @@` and line-number gutter → `no change`; 0 calls (AC 14)
Proof: `uv run pytest tests/test_write_page.py -k "test_page_chrome_is_no_change"`

**C21** - A whole write with an out-of-date stamp, and one with no stamp, raise `page changed since you read it: read it again`, 0 rows, 0 calls; `edit=True` with an old stamp applies (AC 15)
Proof: `uv run pytest tests/test_write_page.py -k "test_stale_whole_write"`

**C22** - `machine/p_205.md` with no rows → `saved …`, entities `[P-205]`, README lists `machine/P-205.md`; a later write to `machine/P-205.md` lands on the same page. `README.md`, `part/6205.md`, `area/x.md`, `machine/P-101`, `readme.md`, `machine/x/P-101.md` raise `pages are machine/<id>.md, model/<id>.md or general.md` (AC 16)
Proof: `uv run pytest tests/test_write_page.py -k "test_new_page_for_new_subject or test_write_to_non_page_refused"`

**C23** - A non-text path / text, a non-bool personal / edit, a text `messages` → `ValidationError`; a missing `run_id` → `ValidationError` with 0 checkouts (AC 17)
Proof: `uv run pytest tests/test_write_page.py -k "test_write_inputs"`

### S6 - One transaction

**C24** - A write whose second row fails leaves no row of the call (the first archive rolled back too); a version taken by another writer mid-transaction raises `STALE` and rolls back; a line whose active version moved since the read → `refused: page changed since you read it: read it again` (AC 18)
Proof: `uv run pytest tests/test_write_page.py -k "test_one_transaction or test_race_on_a_version_rolls_back or test_line_moved_since_read_is_refused"`

**C25** - One page with an edit, two new lines, a suffix change and a removal → 3 model calls, results in written order then removals (AC 19)
Proof: `uv run pytest tests/test_write_page.py -k "test_model_calls_per_line"`

### Appended after verification

**C26** - A whole write holding deepagents' `@@ lines 1-100 of 132 @@` or `@@ lines 101-132 of 132 @@` (a page read in part) raises `the page was read in part: read it whole, then write it`; the memory missing from the text stays active, 0 calls (AC 15; Verifier finding 1)
Proof: `uv run pytest tests/test_write_page.py -k "test_partial_read_refused"`

**C27** - A memory whose content holds ` · also replace gasket`, written back unchanged, is `no change`; a new line `Check the seal · also the gasket` names only the page subject (AC 8, AC 14; Verifier finding 3)
Proof: `uv run pytest tests/test_write_page.py -k "test_suffix_words_inside_content"`

**C28** - An edit of a memory and a new line widening the same memory in one write: `saved #<id>: …` then `refused: #<id> changes twice in one write: write one change, then the other`; one new version, no stale error (AC 18; Verifier finding 4)
Proof: `uv run pytest tests/test_write_page.py -k "test_one_change_per_memory_per_write"`

**C29** - Two new lines checked to the same type and content → one memory: `saved #<id>: the guard rattles`, then `widened #<id>: also P-109`; entities P-101, P-109 (AC 6; Verifier finding 5)
Proof: `uv run pytest tests/test_write_page.py -k "test_two_new_lines_one_memory"`

**C30** - The same new line written twice (case and spacing differ) is checked once and saved once (AC 4; Verifier finding 7)
Proof: `uv run pytest tests/test_write_page.py -k "test_same_new_line_twice"`

**C31** - A new line whose checked content is a memory already on this subject (written differently) → `no change`, no row (AC 4, AC 6; Verifier finding 7)
Proof: `uv run pytest tests/test_write_page.py -k "test_new_line_repeating_a_memory_of_this_page"`

**C32** - An edit whose checked content equals a rejected memory → `refused: a reviewer rejected this before`, v1 only (AC 3, AC 7; Verifier finding 7)
Proof: `uv run pytest tests/test_write_page.py -k "test_edit_repeating_a_rejected_memory"`

**C33** - A text edit and a new suffix in one line → `saved #<id>: …` and v2 carries P-101 and P-102 (AC 7, AC 8; Verifier finding 7)
Proof: `uv run pytest tests/test_write_page.py -k "test_edit_and_suffix_in_one_line"`

**C34** - A suffix change of a personal `qualification` → `pending review: qualified LV (needs review)`, a candidate (AC 8; Verifier finding 6)
Proof: `uv run pytest tests/test_write_page.py -k "test_suffix_change_personal_needs_review"`

**C35** - A new line on `machine/C-2.md` stores C-2 as a plain subject (Verifier finding 8: plan Assumptions)
Proof: `uv run pytest tests/test_write_page.py -k "test_new_line_on_a_cause_page"`
**C36** - A line written back with its text but without its `#<id>` (`- Pump runs hot`) is not a removal: `no change`, 0 calls, the memory active (AC 13; retargets the pre-verification mutation that finding 2's rule made unreachable)
Proof: `uv run pytest tests/test_write_page.py -k "test_line_rewritten_without_its_id_stays"`

## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (7) | 1 method C1 C23 · 2 result lines C1-C19 · 3 page forms C22 · 4 stale C21 · 5 widen C8 C9 · 6 remove one subject C16 · 7 one transaction C24 | - |
| issue table rows (12) | new said C1 · widen C8 C9 · text changed C11 C12 · suffix C15 · removed other subjects C16 · removed last C16 C17 · From model C18 · nobody said C4 C14 · personal review C3 C13 · id changed C19 · rejected C6 · chrome C20 | - |
| review branches (4) | type review true C9 C12 · type review false C1 C11 · project rule team C2 C3 · project rule personal C3 | - |
| check outcomes (6) | kept C1 · null C4 · ungrounded C4 · assistant_only C4 · other reason C5 · model failure C5 | - |
| page kinds (4) | subject C1 · cause page C15 · model page C18 · general C17 | - |
| suffix kinds (3) | cause C15 · also C15 · affects C15 | - |

## Swept

- validation: C23, C22
- failure modes: C5 (model failure), C24 (write failure, race)
- idempotency: C7 (a repeated line changes nothing)
- authorization: page writes follow the review rule (plan Assumptions); folders come from F11 (another user's rows never on the page)
- concurrency: C21, C24
- data lifecycle: C16, C17 (archive and archive proposals)
- dependency failure: C5
- state transitions: C9, C12, C16, C17 (candidate → active / archived via F6 approve)
- observability: n/a - no logging requirement

## Handoff

- **Settled mid-build:** `diff` counts the text of every written line (id or not) when deciding a removal, as memhub does - an id-changed line is not also read as a removal (C19)
- **Dispatched:** Verifier (independent sub-agent) at `781b58a` - returned, findings closed at `f9508bd` (see verification.md)
- **Boundary:** C1-C25 at `a8004cc`, C26-C36 at `f9508bd`
- **Abandoned:** none
- **Deviations:** none

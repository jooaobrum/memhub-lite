# F11: Page view - checks

Mutations: 5
Build: `uv run ruff check src tests examples`; `uv run python -m compileall -q src`
Plan: `.specs/features/page-view/plan.md`

19 checks in 7 slices · 7 one-way doors · 0 open

## Checks

### S1 - Two folders, the caller's view only

**C1** - anna's user note on P-101 shows on `render("machine/P-101.md", personal=True)` for anna and not on the team page. Bob's personal `machine/P-101.md` raises `NotFound`. A workspace fix of plant-b never shows on plant-a's team page (AC 1)
Proof: `uv run pytest tests/test_pages.py -k "team_and_personal_folders"`

**C2** - On a page with one row of each status (`active`, `archived`, `rejected`, bob's `candidate`, bob's `flag`), only the active row is a memory line, and no line or pending entry shows the other four (AC 1, AC 2)
Proof: `uv run pytest tests/test_pages.py -k "only_active_rows"`

### S2 - Pages and README

**C3** - `machine/P-101.md`, `model/CR-32.md` and `general.md` render when they have an active row. `part/6205.md` (tag type), `machine/P-999.md` (no rows), `general.md` in an empty folder, `readme.md`, `machine/P-101`, `machine/P-101.txt`, `machine/x/P-101.md`, `area/x.md` and a subject with only a pending candidate each raise `NotFound` (AC 3)
Proof: `uv run pytest tests/test_pages.py -k "page_exists or not_found_paths"`

**C4** - The README lists, in this order, `- machine/P-101.md: 3 memories, last 2026-11-03`, `- machine/P-102.md: 1 memory, last 2026-10-02`, `- model/CR-32.md: ...`, `- general.md: ...`. A `From model` copy is not counted. An empty folder's README holds `<!-- no pages yet -->` (AC 4)
Proof: `uv run pytest tests/test_pages.py -k "readme"`

**C5** - `add(..., entities=[{machine, " p 205"}])`, `add(..., entities=[{machine, "p_205"}])`, extraction naming `p-205` and `propose` all store `P-205`. A `part` id `ab_1` stays `ab_1`. `render("machine/p_205.md")` reads the same page as `machine/P-205.md`. A row stored before as `p-205` shows on it. `search` and `get_all` with filter `{machine, "p 205"}` find the `P-205` rows (AC 5)
Proof: `uv run pytest tests/test_pages.py -k "subject_ids_normalised"`

### S3 - One memory, many subjects

**C6** - A fix on P-101 + P-102 shows under the same `#<id>` with `· also P-102` on P-101 and `· also P-101` on P-102. A fix on P-101 + CV-12 with cause C-2 shows `· cause C-2 · also CV-12` on P-101, `· cause C-2 · also P-101` on CV-12, and `· affects CV-12, P-101` on `machine/C-2.md` (AC 6)
Proof: `uv run pytest tests/test_pages.py -k "shared_memory_suffixes"`

### S4 - Sections and lines

**C7** - Sections come in memory.md type order (`## Safety`, `## Machine fact`, `## Fix`, `## Known issue`) whatever the write order. A type with no row has no heading. Lines inside a section go by `observed_at` (2026-10-02 before 2026-11-03 although written after it) (AC 7)
Proof: `uv run pytest tests/test_pages.py -k "sections_follow_memory_md"`

**C8** - A line reads `#<8 hex> [added] <content> (YYYY-MM-DD)`, with the content's whitespace collapsed and the UTC date of `observed_at` (23:30 at UTC-3 is the next day). Two memory ids sharing their first 9 hex are shown with 10 hex, and a third memory on that page keeps 8 (AC 8)
Proof: `uv run pytest tests/test_pages.py -k "line_format or short_ids"`

**C9** - Tags: `reviewed_by = "lead-03"` → `[reviewed]` + content even with a quote; evidence `assertion: inferred` → `[inferred]`; `reviewed_by = "auto"` and a user quote → `[said] "<quote>"`; a quote with no `role` → `[said]`; only an assistant quote → `[added]`; a direct `add` → `[added]` (AC 9)
Proof: `uv run pytest tests/test_pages.py -k "tags_by_provenance"`

**C10** - Extraction (`add(..., infer=True)`) stores `role` on each message quote (`user`, and `assistant` for an assistant quote kept beside a user one) (AC 9)
Proof: `uv run pytest tests/test_pages.py -k "evidence_role"`

**C11** - A subject page starts with `# Memory: P-101 (plant-a)` and the stamp comment line, then the model link, a blank line, and `## How to read this` with the shared-line text naming `P-101`. `general.md` is titled `# Memory: general (plant-a)`, the personal README `# Memory (tech-42)` (AC 10)
Proof: `uv run pytest tests/test_pages.py -k "header"`

### S5 - Model pages

**C12** - P-101 and P-102 with `model: CR-32` and a CR-32 known issue: both machine pages show `model: CR-32 → model/CR-32.md` and `## From model CR-32 (shared by 2 units)` with the known issue line after their own sections. A single unit says `(shared by 1 unit)`. A model with no active row shows the link and no section. A known issue on P-101 *and* CR-32 is not repeated under `From model` on P-101 (AC 11)
Proof: `uv run pytest tests/test_pages.py -k "from_model"`

**C13** - `model/CR-32.md` shows `units: P-101, P-102` under its header (AC 12)
Proof: `uv run pytest tests/test_pages.py -k "model_page_units"`

### S6 - Pending review and stamp

**C14** - tech-42's own fix candidate on P-101, flag and archive proposal show, oldest first, as `- [pending] <text>. Proposed <date>.`, `- [flag] <text>. Noted <date>.`, `- [pending] archive #<id>: <text>. Proposed <date>.` under `## Pending review (yours, not usable yet)`. Bob's candidate on P-101 is absent from tech-42's page. A P-102 candidate is not on P-101. With none pending, the heading is absent (AC 13)
Proof: `uv run pytest tests/test_pages.py -k "pending_section"`

**C15** - The stamp is 12 hex = sha256 of the memory lines joined by `\n`. It changes when a line is added, edited (update), removed (delete) or a `From model` line changes. It stays when a pending candidate is added or the render time moves (AC 14)
Proof: `uv run pytest tests/test_pages.py -k "stamp"`

**C16** - The issue's sample machine page (Safety, Machine fact, Fix with `· also` and `· cause`, From model, Pending review), seeded with its ids and dates, renders the expected text line for line apart from the render time (AC 6, 7, 8, 10, 11, 13)
Proof: `uv run pytest tests/test_pages.py -k "sample_machine_page"`

### S7 - Inputs

**C17** - `render(5)`, `render("general.md", personal="yes")` raise `ValidationError`. `Memory.render("general.md")` with no `run_id` raises `ValidationError` with 0 checkouts (AC 15)
Proof: `uv run pytest tests/test_pages.py -k "render_inputs"`

**C18** - Rendering every page of a seeded folder makes 0 model calls and 0 embed calls, and the table's row count and newest `created_at` are unchanged (AC 16)
Proof: `uv run pytest tests/test_pages.py -k "render_reads_only"`

### Appended after verification

**C19** - A pending candidate whose memory id shares its first 8 hex with an active line leaves that line's `#cccccccc` and the page stamp unchanged; pending rows show no id (AC 8, AC 14; Verifier finding 1)
Proof: `uv run pytest tests/test_pages.py -k "short_ids_ignore_pending_rows"`

## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (7) | 1 method C1 C17 · 2 paths C3 C5 · 3 line C8 C9 C6 · 4 header C11 · 5 stamp C15 · 6 subject id C5 · 7 model link C12 C13 | - |
| folders (2) | team C1 · personal C1 | - |
| statuses on a page (5) | active C2 · archived C2 · rejected C2 · candidate (own C14, other's C2) · flag (own C14, other's C2) | - |
| page kinds (4) | README C4 · subject C3 · model C13 · general C3 C11 | - |
| NotFound paths (9) | tag type C3 · no rows C3 · empty general C3 · wrong case C3 · no `.md` C3 · other extension C3 · extra `/` C3 · undeclared folder C3 · pending only C3 | - |
| suffixes (3) | also C6 · cause C6 · affects C6 | - |
| tags (6) | reviewed C9 · inferred C9 · said C9 · added C9 · role missing C9 · assistant only C9 | - |
| pending kinds (3) | candidate C14 · flag C14 · archive proposal C14 | - |
| normalisation places (6) | add C5 · propose C5 · extraction C5 · filters C5 · render path C5 · stored lower case C5 | - |
| stamp triggers (6) | add C15 · edit C15 · remove C15 · model line C15 · pending (no change) C15 · time (no change) C15 | - |

## Swept

- validation: C17, C3
- failure modes: n/a - a read; a store error propagates unchanged
- idempotency: C15 (two renders of an unchanged folder give the same stamp)
- authorization: C1, C2, C14 (another user's rows and pending never show)
- concurrency: n/a - one read query; #12 uses the stamp to detect a page changed between read and write (C15)
- data lifecycle: C5 (stored lower-case ids still show), C10
- dependency failure: n/a - no model call (C18)
- state transitions: C2, C14
- observability: n/a - no logging requirement

## Handoff

- **Settled mid-build:** none
- **Dispatched:** Verifier (independent sub-agent) at `6ef9e53` - returned, 7 findings closed at `c59f495`
- **Boundary:** C1-C18 closed at `6ef9e53` (`6ef9e53` for the code)
- **Abandoned:** none
- **Deviations:** C16's expected page adds the `model: CR-32` fact line, which the issue's sample omits from its Machine fact section (the link comes from that fact, so it is a memory line); plan door 1 names `PageLine.row` (a dict) instead of `record`

# F11: Page view (one page per machine / model, sections per type)

**Approved**: 2026-11-23 - user: "Using tlc spec lean skill, plan it. Auto-approve and start implementation. I'll review just the proofs so pay attention to it." Decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

A deepagents agent reads its memory as files under `/memories/` (#13). memhub-lite can only answer
calls (`search`, `get_all`). There is no file an agent can open to see what is known about P-101:
its facts, the fixes done on it, what applies to every unit of its model, and what still waits for
review. Without that file the agent searches blindly. It also cannot write a line back (#12), because
#12 compares the written page with the current one by `#<id>`. The evidence is issue #11 (its layout
and its sample page) and memhub PR #43 `src/memhub/pages.py`. The source gives no incident.

When this ships, `Memory.render(path, personal=)` returns a page rebuilt from the database on every
read. The team folder holds the workspace's rows and the personal folder holds the caller's own.
There is a `README.md`, one page per `isolate` subject (`machine/P-101.md`, `model/CR-32.md`), and a
`general.md`. A memory with several subjects shows on each of their pages under one id. Nothing about
a page is stored.

## Shape

This reuses the stored rows and the F6 fields (`reviewed_by`, `flag`, candidates) as they are. A new
`pages.py` turns a folder's rows into a page and stores nothing. The layout, sections, suffixes, tags,
ids and stamp are pure functions in `pages.py` over plain row dicts. `Memory.render` only reads the
rows and calls `build_page`. pytest reaches both, through `Memory` on the Postgres fixture.

1. app / #13 backend → `Memory.render(path, personal=False)` / `ScopedMemory.render` (new, in `memory.py` (exists)) - ids checked (`CallContext`), `Folder` chosen: team = `scope="workspace"`, personal = `scope="user"` and the caller's `user_id`
2. `pages.parse_path` (new) - `README.md`, `general.md` or `<isolate entity type>/<id>.md`, the id normalised by `subject_id`. Anything else raises `NotFound`
3. `Store.folder_rows` (new, in `store.py` (exists)) - one query: the folder's `active` rows, plus the caller's own `candidate` / `flag` rows in the folder (`created_by` is the caller or `user:<caller>`)
4. `pages.build_page(project, folder, path, rows, now)` (new) - groups rows by subject, renders the header, model link / units, sections per type, `From model`, `Pending review`, short ids and stamp. A subject page or `general.md` with no active row raises `NotFound`
5. out: `Page(path, title, text, stamp, lines)`. Nothing is written

```mermaid
sequenceDiagram
    participant A as App / #13 backend
    participant M as Memory (memory.py)
    participant P as pages.py
    participant S as Store (Postgres)
    A->>M: 1. render("machine/p_101.md", personal=False)
    M->>P: 2. parse_path → (machine, P-101)
    M->>S: 3. folder_rows(workspace, scope, caller)
    S-->>M: 3. active rows + caller's pending rows
    M->>P: 4. build_page(project, folder, path, rows, now)
    P-->>A: 5. Page(text, stamp, lines)
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | "subject" = an entity of an `isolate` type. Its id is normalised by `subject_id` (trimmed, upper case, each space and `_` → `-`) on `add` / `propose` / `infer` `entities=`, on extracted entities, in exact entity filters (`id` or `{in: [...]}`) of an isolate type (`search`, `get_all`), and when a page is read. `prefix` / `contains` filters are compared as given. Today ids are stored as given, so `p-101` and `P-101` are two machines |
| domain | an entity may carry `role: "cause"` (already allowed by `_entities`). Pages read it; no migration |
| stored data | nothing to migrate: rows stored before with a lower-case id are normalised when a page is read (they show on `P-101`), but an exact filter on `p-101` now looks for `P-101` |
| stored data | F5 message evidence gains `"role"` (`user` / `assistant`) so a page can tell a user quote. Older evidence without `role` counts as the user's (as memhub) |
| readers | #12 `write_page` (diff by `#<id>`, stamp), #13 backend (`read`, `ls`, `grep`, `glob` over pages) |

```mermaid
erDiagram
    MEMORY_ROW }o--o{ SUBJECT : "entities (isolate types; role cause)"
    MEMORY_ROW ||--o{ EVIDENCE : "evidence (message quote: role)"
    SUBJECT ||--|| PAGE : "rendered as <type>/<id>.md"
    MEMORY_ROW }o--|| MACHINE_FACT_LINK : "keyed fact whose key is an isolate type (model)"
```

New: nothing stored. A `Page` is built per read. One-way constraints: page paths and line format (doors 2, 3).

## Surface

None - no route. `Memory.render` / `ScopedMemory.render` and the returned `Page` are consumed by #12 and #13 and are pinned in Landing.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Method | `Memory.render(path: str, *, personal: bool = False, workspace_id=, user_id=, run_id=, agent_id=, roles=) -> Page`; `ScopedMemory.render(path, *, personal=False)`; `Page` exported from `memhub_lite` with `path`, `title`, `text`, `stamp`, `lines: list[PageLine(id, memory_id, tag, text, section, row)]` (`row`: the version row as a dict, embedding left out; `pages.py` cannot import `Record` from `memory.py`) | returning `str`: #12 needs the lines with their memory ids and the stamp |
| 2. Paths | `README.md`, `general.md`, `<isolate entity type>/<SUBJECT-ID>.md`, relative to the folder; another form or an unknown subject → `NotFound` | `team/plant-7/...` absolute paths: the folder roots are #13's settings, not memory's |
| 3. Line | `#<hex prefix ≥ 8, longer only on a collision on that page> [said\|reviewed\|inferred\|added] <text>[ · cause <ids>][ · also <ids>][ · affects <ids>] (<observed_at YYYY-MM-DD, UTC>)` | memhub's line without suffixes: one memory on many subjects must say so on each page (#12 diff reads the suffixes) |
| 4. Header | `# Memory: <subject id or "general"> (<folder label>)` then `<!-- memhub · rendered <UTC ISO> · stamp <12 hex> · read-only view, rebuilt from the database -->`; README `# Memory (<label>)` | — (memhub's header, kept so #12 finds the stamp) |
| 5. Stamp | first 12 hex of sha256 over the page's memory lines (type sections and `From model`) joined by `\n`, in page order | the whole text: the render time would change it on every read |
| 6. Subject id | `subject_id(s) = s.strip().upper()` with each space and `_` replaced by `-`, applied to isolate types only | case-insensitive matching on read only: `add` and the page would disagree on `P-205` |
| 7. Model link | a keyed fact on a subject whose `key` names another isolate entity type (`machine_fact` key `model`) links that subject to `<key>/<subject_id(value)>.md` | a link hard-coded to `machine_fact.model`: memory.md names the types |

- Nothing else in this change is hard to reverse

## Criteria

### S1: Two folders, the caller's view only (P0)

**Acceptance Criteria**

1. `render(path)` SHALL read the team folder: rows with `scope = "workspace"` of the caller's workspace. `render(path, personal=True)` SHALL read the personal folder: `scope = "user"` rows of the caller. Another user's user rows, another workspace's rows and other users' pending rows SHALL never show
   - anna's note on P-101 shows on her personal `machine/P-101.md`, not on the team page, and bob's personal `machine/P-101.md` is `NotFound`
2. Only `active` rows SHALL be memory lines. `archived`, `rejected` and other users' `candidate` / `flag` rows never show

### S2: Pages and README (P0)

**Acceptance Criteria**

3. A page `<entity type>/<id>.md` SHALL exist for each `isolate` entity type × id that has at least one active row in the folder. `general.md` SHALL hold the active rows with no isolate subject. IF a page has no active row, or the path is not one of door 2's forms (a `tag` type folder, `README` in another case, a missing `.md`, an extra `/`), THEN `NotFound`
   - `part/6205.md` (tag) → NotFound; `machine/P-999.md` with no rows → NotFound; `general.md` in an empty folder → NotFound
4. `README.md` SHALL list every page that exists, one line each, `- <path>: <n> memor(y|ies), last <YYYY-MM-DD>`. n counts the page's own active rows (not `From model` copies) and the date is their newest `observed_at`. Lines are ordered by entity type as in memory.md, then by id, with `general.md` last. An empty folder's README SHALL say `<!-- no pages yet -->`
5. Subject ids SHALL be normalised the same way on read, `add` and filters: `p 205`, `p_205`, ` P-205 ` → `P-205`. `render("machine/p_205.md")` reads `P-205`, and a row stored before as `p-205` shows on it. Tag ids are left as given

### S3: One memory, many subjects (P0)

**Acceptance Criteria**

6. A memory SHALL show on the page of each of its isolate subjects (a `cause` included) under the same `#<id>`. On subject S's page the suffixes SHALL be, in this order: ` · cause <causes other than S>`, then ` · also <non-cause subjects other than S>` when S is not a cause, or ` · affects <non-cause subjects>` when S is a cause. Ids are sorted and comma-separated, and a suffix with no ids is left out
   - fix on P-101 + P-102 → `· also P-102` on P-101 and `· also P-101` on P-102
   - fix on P-101 + CV-12 with cause C-2 → `· cause C-2 · also CV-12` on P-101; `· affects CV-12, P-101` on C-2 (strong case)

### S4: Sections and lines (P0)

**Acceptance Criteria**

7. Memory lines SHALL be grouped under `## <Type>`, one section per type in memory.md order, the name made readable (`machine_fact` → `Machine fact`, `fix` → `Fix`). Empty sections are left out. Within a section, lines go by `observed_at`, then `created_at`, then memory id
8. Each line SHALL follow door 3. The id is the shortest hex prefix of the memory id, at least 8, that no other memory on the page shares. The date is the `observed_at` UTC date
   - two memory ids sharing their first 9 hex → both shown with 10
9. The tag SHALL be `[reviewed]` when `reviewed_by` is a person (not empty and not `auto`). Else `[inferred]` when an evidence entry has `"assertion": "inferred"`. Else `[said]` when an evidence entry has a quote whose `role` is `user` or missing, and then the text is that quote in double quotes. Else `[added]`
   - approved fix with a quote → `[reviewed]` + content; extracted profile (`reviewed_by = auto`, user quote) → `[said] "<quote>"`; direct `add` → `[added]`; a row whose only quote is the assistant's → `[added]`
10. The page SHALL open with door 4's header, then (subject pages) the model link or units line, then `## How to read this` (memhub's text plus the line about shared lines, which names the page's subject), then the sections

### S5: Model pages (P1)

**Acceptance Criteria**

11. WHEN a subject has an active keyed fact whose key names another isolate entity type (door 7) THEN its page SHALL show `<key>: <ID> → <key>/<ID>.md` under the header, and `## From model <ID> (shared by <N> unit(s))` after its own sections. That section copies the linked page's active lines (left out when it has none, never repeating a line already on the page). N counts the subjects that link to `<ID>` in this folder
    - P-101 and P-102 both `model: CR-32`, one CR-32 known issue → `## From model CR-32 (shared by 2 units)` on both machine pages
12. The linked page (`model/CR-32.md`) SHALL show `units: <ids>` (sorted, comma-separated) under its header

### S6: Pending review (P0)

**Acceptance Criteria**

13. A page SHALL end with `## Pending review (yours, not usable yet)`, listing the caller's own `candidate` and `flag` rows in this folder for the page's subject (no isolate subject → `general.md`), oldest first: `- [pending] <text>. Proposed <date>.`, `- [flag] <text>. Noted <date>.`, and `- [pending] archive #<id>: <text>. Proposed <date>.` for an archive proposal. The section SHALL be left out when empty and never shows another user's
14. The stamp SHALL be door 5. A new active line, an edited one, a removed one, or a change in a `From model` line changes it. A new pending row or another render time does not

### S7: Inputs (P1)

**Acceptance Criteria**

15. IF `path` is not a text, or `personal` is not a bool, THEN `render` SHALL raise `ValidationError`. IF the ids are missing THEN `ValidationError` before any SQL (F1 rule)
16. Rendering SHALL make no model call and no embed call, and write nothing

## Out of scope

| Excluded | Why |
| --- | --- |
| Writing a page back, widen, remove from one subject | #12 |
| The `/memories/` backend, folder roots `team/<ws>`, `user/<uid>`, `ls` / `grep` / `glob` | #13 |
| A memory index, summaries of large pages | lean rule: memhub #44 is P2 |
| memory.md `areas` on pages | lean rule of issue #11 |
| Migrating stored ids to normalised form | they are normalised when read. A one-off migration is the app's call |
| Rendering another user's personal folder (an approver's view) | the issue: "another user's rows never show" |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| "A row the caller can see" for page existence | an active row in the folder. A subject with only pending rows has no page yet | candidates are not usable memory, and "pages appear with their first memory" | n |
| `README.md` | always renders, even empty | it is the folder's index | n |
| "The caller's own" pending | `created_by` is the caller or `user:<caller>` | a workspace edit proposal keeps the original author in `user_id` | n |
| `[inferred]` | an evidence entry with `"assertion": "inferred"`; nothing in memhub-lite writes it yet | the PRD does not define inferred; memhub's tag kept for #12 | n |
| Tag precedence | reviewed > inferred > said > added | memhub AD-063 | n |
| Model link | generic: a keyed fact whose key names an isolate entity type | the issue's `machine_fact` / `model` is the maintenance case of it | n |
| Search filters | exact ids of isolate types normalised too; `prefix` / `contains` left as given (a partial id cannot be trimmed safely; Verifier finding 6) | otherwise `filters={"entities": [{machine, "p-101"}]}` finds nothing after `add` normalised it | n |
| Section order inside a type | `observed_at`, then `created_at`, then memory id | deterministic, so the stamp is stable | n |

**Open questions:** none - all resolved or logged above.

## Differences from the source

None - the product matches the source

## Sources

- [Issue #11 F11: Page view](https://github.com/jooaobrum/memhub-lite/issues/11) - binding - layout, the sample machine page, "Done when", lean rules
- memhub PR #43 `src/memhub/pages.py` (local checkout, read 2026-11-23) - binding for page format, line format, stamp, How-to-read, pending lines
- [Issue #12](https://github.com/jooaobrum/memhub-lite/issues/12), [#13](https://github.com/jooaobrum/memhub-lite/issues/13) - binding for what they read (S1, S14, S17-S20)
- `.specs/STATE.md` AD-025 - AD-027 (reviewed_by, flags, proposals) - binding

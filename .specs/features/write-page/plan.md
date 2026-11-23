# F12: Write a page back (changes, widen, remove from one machine)

**Approved**: 2026-11-23 - user: "Read issues 12, 13 and 9, in order. Using tlc spec lean skill, plan it. Auto-approve and start implementation. I'll review just the proofs so pay attention to it." Decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

F11 renders a page per subject (`machine/P-101.md`). A deepagents agent (#13) changes memory the only
way it knows: it writes the file back. memhub-lite has no call that takes a written page and turns it
into changes. Without it the agent can read memory but never keep what the user says, and a shared fix
(P-101 + P-102) can only be copied or lost, never widened or taken off one machine. The evidence is
issue #12 (its result table) and memhub PR #43 `src/memhub/pages.py` (`diff`, `Writer`, `write_page`).
The source gives no incident.

When this ships, `Memory.write_page(path, text, personal=, edit=, messages=)` compares the written page
with the current one by `#<id>`, and each changed line becomes one change in the database: a new memory,
a widened one, a new version, a subject taken off, an archive, a flag or a refusal. Each change returns
one result line the agent reads.

## Shape

This reuses F11's page (`build_page`, `PageLine`, the stamp), F10's `check_line` (one call per added or
edited line text), F6's review rule (`needs_review`), candidates, flags and archive proposals, and F7's
rejected-repeat test. `pages.py` gains the pure `diff` (written text → ops) and the `PageChange` result.
`memory.py` gains `write_page`, which plans every op (model and embed calls, reads) and then writes them
all in one transaction. pytest reaches both through `Memory` on the Postgres fixture with `FakeChatModel`.

1. app / #13 backend → `Memory.write_page(path, text, personal=, edit=, messages=)` / `ScopedMemory.write_page` (new, in `memory.py` (exists)) - ids checked, `path` parsed by `pages.parse_path` (exists); `README.md` or an unknown folder → `ValidationError` naming the page forms
2. `Store.folder_rows` + `pages.build_page` (exist) - the current page; a subject with no rows gives an empty page (new subject)
3. stale guard - `edit=False` and the written `stamp` ≠ the current stamp → `ValidationError(STALE)`, nothing written
4. `pages.diff(page, text, isolated)` (new) - ops in written order, then removals in page order: `new`, `edit`, `subjects`, `remove`, `refused`
5. plan each op - `extract.check_line` (exists) for `new` / `edit` text, `embed`, `Store.rejected` (exists), widen lookup over the folder's active rows, `Store.versions` (exists) to check the line's version is still active
6. `Store.tx()` (exists, made re-entrant) - every planned row written in one transaction
7. out: `list[PageChange]` (`kind`, `line`, `memory_id`); `[PageChange("no change")]` when nothing changed

```mermaid
sequenceDiagram
    participant A as App / #13 backend
    participant M as Memory.write_page
    participant P as pages.py
    participant X as extract.check_line
    participant S as Store (Postgres)
    A->>M: 1. write_page("machine/P-107.md", text, messages)
    M->>S: 2. folder_rows
    M->>P: 2. build_page (current page, stamp)
    M->>M: 3. stamp check (edit=False)
    M->>P: 4. diff → ops
    loop each op
      M->>X: 5. check_line (new / edit text only)
      M->>S: 5. rejected, versions, widen target
    end
    M->>S: 6. one transaction: every row
    M-->>A: 7. [PageChange.line, ...]
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | "a line's subjects" = the page subject (with its `cause` role kept) + every id in its ` · cause` / ` · also` / ` · affects` suffixes (`cause` ids carry `role: "cause"`). A suffix id is typed by the memory's own subject of that id, else the page subject's type, else the first isolate type (`general.md`) |
| domain | widen (MVP) = an active memory in the folder of the same type whose content equals the checked content after trimming and case-folding, and that lacks a subject of the line. Never a copy |
| stored data | no migration. New rows use existing columns: a widen / subject change / edit is version n+1 of the same `memory_id`; a flag is a `flag` row; an archive proposal is a candidate with `payload._action = "archive"` (F6) |
| stored data | evidence of a line: `{"kind": "message", "id", "quote", "role": "user", "run_id"}`; a flag: `{"kind": "run", "id": run_id}`. `agent_id` = the caller's, default `"deepagents"` |
| store | `Store.tx()` is re-entrant per context: a `tx()` opened inside another reuses its cursor, so one `with store.tx():` makes every write one transaction |
| pages | `PageLine` gains `suffix` (the rendered suffix) and `home` (`model/CR-32.md` for a `From model` line, else None) |
| readers | #13 backend (`write`, `edit`); F6 `approve` / `reject` settle the candidates it writes unchanged |

```mermaid
stateDiagram-v2
    [*] --> new_memory: new line, said, no repeat
    [*] --> widen: new line repeats a memory on another subject
    [*] --> flag: nobody said it
    active_n --> active_n1: edit / suffix / widen / remove-subject, no review
    active_n --> candidate_n1: same, review → approve flips it, archives n
    active_n --> archived: last subject removed, no review
    active_n --> archive_proposal: last subject removed, review → approve archives
```

## Surface

None - no route. `Memory.write_page` / `ScopedMemory.write_page` and `PageChange` are consumed by #13 and pinned in Landing.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Method | `Memory.write_page(path: str, text: str, *, personal: bool = False, edit: bool = False, messages: list[dict] \| None = None, workspace_id=, user_id=, run_id=, agent_id=, roles=) -> list[PageChange]`; `ScopedMemory.write_page(path, text, *, personal=False, edit=False, messages=None)`; `PageChange(kind, line, memory_id)` exported from `memhub_lite` | a `WriteResult`: the agent reads lines, and a removal or refusal is no `Event` |
| 2. Result lines | exactly issue #12's table: `saved #<id>: <text>`, `pending review: <text>[ (needs review)]`, `widened #<id>: also <S>`, `pending review: widen #<id> to <S>`, `removed <S> from #<id>`, `pending review: remove <S> from #<id>`, `archived #<id>`, `pending review: archive #<id>`, `flag: <text> (no supporting quote)`, `refused: <reason>`, `no change` | memhub's lines without widen / remove-subject |
| 3. Page forms on write | `general.md` or `<isolate type>/<id>.md`; anything else (README, tag folder, other form) → `ValidationError("pages are machine/<id>.md, model/<id>.md or general.md")` (types from memory.md) | writing README: it is an index |
| 4. Stale | `edit=False`: the text's `stamp <12 hex>` must equal the current page's (a page with no rows takes any text) else `ValidationError("page changed since you read it: read it again")`, nothing written. `edit=True` is never stale | memhub: kept |
| 5. Widen | same type, same content (trim + case-fold), active, same folder, missing ≥ 1 line subject → version n+1 with the missing subjects added and the line's evidence appended | a new memory per machine (a copy) |
| 6. Remove from one subject | the page subject removed from the entities in version n+1; when it was the last isolate subject (or the page is `general.md`) the memory is archived (or proposed for archiving) | archive on any removal: P-102 would lose it |
| 7. One transaction | every row of one call in one `Store.tx()`; a concurrent writer of the same version rolls all back and raises `ValidationError(STALE)` | one transaction per line (memhub): a half-applied page |

- Nothing else in this change is hard to reverse

## Criteria

### S1: New lines (P0)

**Acceptance Criteria**

1. WHEN a line with no `#<id>` is written THEN `check_line` SHALL be called once with the line, the folder scope and the line's subjects. A kept memory SHALL be written with those subjects and the review rule (F6): active → `saved #<8 hex>: <content>`, candidate → `pending review: <content>`, and in the personal folder ` (needs review)` appended
2. WHEN `check_line` finds nothing said (`None`), or its reason is `ungrounded` or `assistant_only`, THEN a `flag` row SHALL be written (type = the first memory.md type the folder may hold, content = the line, the line's subjects) and the line is `flag: <text> (no supporting quote)`. Any other reason → `refused: <reason>`. A model failure → `refused: memory check failed, try again`
3. WHEN the kept memory is close to a rejected one (F7 rule: same comparable subjects, same text or similarity ≥ `reconcile.duplicate`) THEN nothing SHALL be written: `refused: a reviewer rejected this before`
4. A new line whose text is already a line, a memory or a pending row of the page SHALL change nothing and call no model
5. Evidence SHALL hold `{"kind": "message", "id", "quote", "role": "user", "run_id"}`; `agent_id` is the caller's, default `"deepagents"`; `observed_at` the quoted message's timestamp, else now

### S2: Widen, never copy (P0)

**Acceptance Criteria**

6. WHEN the kept memory has the type and content (trim + case-fold) of an active memory in the folder that lacks one of the line's subjects THEN that memory SHALL get version n+1 with the missing subjects and the line's evidence appended, and no new memory: `widened #<id>: also <S>` (active, n archived) or `pending review: widen #<id> to <S>` (candidate, n stays until approve)

### S3: Edits and suffixes keep the id (P0)

**Acceptance Criteria**

7. WHEN a line's text changes and its id is kept THEN `check_line` SHALL be called once (types = the memory's type) and version n+1 of the same `memory_id` written: fields merged over the payload (a keyed `key` kept), re-embedded, review rule → `saved #<id>: <content>` / `pending review: <content>`. A line nobody said → flag, the memory unchanged
8. WHEN only a suffix changes (` · also` / ` · cause`) THEN version n+1 SHALL carry the written subjects, content unchanged, no model call, same result lines
9. Every page showing the memory SHALL show the new version (one `memory_id`, `history` has n+1 versions)

### S4: Removals (P0)

**Acceptance Criteria**

10. WHEN a line is gone (id and text) and its memory has another isolate subject THEN version n+1 SHALL drop this page's subject: `removed <S> from #<id>` (active) / `pending review: remove <S> from #<id>` (candidate)
11. WHEN it was the memory's last subject, or the page is `general.md`, THEN the memory SHALL be archived `archived #<id>`, or proposed for archiving `pending review: archive #<id>` (F6 archive proposal)

### S5: Guards (P0)

**Acceptance Criteria**

12. An edit or removal of a `## From model …` line SHALL change nothing: `refused: #<id> belongs to model/<ID>.md: edit it there`
13. An id the page does not show, or one written on two lines, SHALL change nothing for those lines: `refused: line #<id> id changed`
14. The header, `## How to read this`, the model link / units line, the pending section, deepagents' `@@ lines … @@` and line-number gutter SHALL be ignored; a write that changes only them returns `no change`
15. IF `edit=False` and the stamp is out of date (or missing on a page with rows) THEN `ValidationError(STALE)` and nothing written. `edit=True` SHALL apply to the current page
16. Writing `machine/p_205.md` for a subject with no rows SHALL create its first memory under `P-205`. `README.md`, a tag folder or any other form → `ValidationError` naming the page forms
17. IF `path` / `text` is not a text, `personal` / `edit` not a bool, `messages` not a list, THEN `ValidationError`; missing ids → `ValidationError` before any SQL

### S6: One transaction (P0)

**Acceptance Criteria**

18. Every change of one call SHALL be written in one transaction: when a write fails, none of the call's rows remain
19. One `check_line` call per added or edited line text, none for removals or suffix-only changes; no reconcile, no judge

## Out of scope

| Excluded | Why |
| --- | --- |
| Reconcile / judge on page writes (keyed slot CONFLICT, near-duplicates) | issue lean rule: "No reconcile/judge in the MVP"; F4 replaces the MVP repeat rule later |
| Moving a personal note to the team folder through the agent | issue: F6 `promote` stays an API call |
| The `/memories/` backend | #13 |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Flag type | the first memory.md type the folder's scope may hold | a flag needs a type column; memhub used `fact` or the first type | n |
| A new line on a cause's page | the page subject is a plain subject; a cause only through ` · cause` | a new line says nothing about causes (Verifier finding 8) | n |
| Suffix ids | a suffix is ` · cause|also|affects` followed by ids only (no spaces); words after ` · also` are text | content may hold ` · also replace gasket` (Verifier finding 3) | n |
| One change per memory per call | a second change of a memory in the same call is refused (`changes twice in one write`) | two version n+1 rows would collide (Verifier finding 4) | n |
| A page read in part | a whole write holding a partial `@@ lines a-b of N @@` window is refused; the #13 backend serves pages whole | unread lines would read as removed (Verifier finding 1) | n |
| A suffix id's entity type | the memory's own subject with that id, else the page subject's type, else the first isolate type | suffixes print ids only | n |
| Permission | page writes follow the review rule only (no approver role check); a waiting change goes to the approver | issue: "Saved vs pending follows … the same rule as add" | n |
| `(needs review)` | appended to `pending review: <text>` of new and edited lines in the personal folder | issue row "type needs review in personal folder" | n |
| Widen with nothing missing | an identical memory already on this subject → no change | it is already on the page | n |
| Concurrency | the line's version is checked when planned (`refused: page changed…` for that line); a race inside the transaction raises `ValidationError(STALE)` | one transaction per call (door 7) | n |
| `created_by` of page changes | the caller's `user_id` (plain), so the pending section shows them as the caller's | F11 pending reads `created_by` | n |

**Open questions:** none - all resolved or logged above.

## Differences from the source

| Source says | Product does | Why |
| --- | --- | --- |
| memhub: one unit of work per line | one transaction per call | issue #12 "Every change of one write runs in one transaction" |
| memhub: no widen, removal always archives | widen and remove-from-one-subject | issue #12 table |

## Sources

- [Issue #12 F12](https://github.com/jooaobrum/memhub-lite/issues/12) - binding - result table, done-when, lean rules
- memhub PR #43 `src/memhub/pages.py` `diff` / `Writer` / `write_page` (local checkout `chinook`, read 2026-11-23) - binding for diff rules (gutter, `@@`, ids, removal by id and text)
- `.specs/STATE.md` AD-025 - AD-033 - binding

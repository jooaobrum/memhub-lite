# F7: Agent integration (re-scoped: `propose` only)

**Approved**: 2026-11-23 - user: "go ahead" after the plan listed its open questions with recommended answers; every recommended answer is taken. Other decisions not asked are logged in Assumptions with `Confirmed? = n`

**Scope decision to confirm:** issue #7's scope change says #13 (deepagents file tools over `/memories/`)
supersedes the LangChain middleware and tools examples for the MVP: priority P2, or close. This plan
keeps the part #12 still needs and drops the rest:

| Issue #7 item | This plan |
| --- | --- |
| `propose(type, fields, approve=, memory_id=, user_requested=)` | **kept**: it is L3 / L16 of the PRD, and #12 `write_page` needs the same rules for each line (review rule, rejected-repeat refusal, the owner's own candidate). One implementation, called by #12 |
| A proposal close to a rejected one is refused unless `user_requested` | **kept** (same reason) |
| `examples/maintenance/middleware.py` (example 3) | **dropped**: superseded by #13 |
| `examples/maintenance/tools.py` (example 4) | **dropped**: superseded by #13 |

The alternative is to close #7 and let #12 write these rules inside `write_page`. Then `propose` (L16) is
never shipped, and the rules are written for page lines only.

## Problem

After F6, an app or an agent can only `add` a memory, which the review rule may let in at once, and which
reconcile may MERGE into anything close. An agent that wants to *suggest* knowledge (a fix it thinks the
technician confirmed) has no call that always waits for a person, no way to correct its own pending
suggestion, and nothing stops it from proposing again what a reviewer just rejected. The evidence is
PRD L16, issue #7, and #12's result lines `pending review: ...` and `refused: a reviewer rejected this
before`.

When this ships, `propose(...)` writes a candidate (or an active memory when the caller may approve and
asks to), corrects the caller's own pending candidate by `memory_id`, and refuses a proposal close to a
rejected one unless the user asked for it.

## Shape

`propose` is a thin call in `memory.py` over F6's `_write` (reconcile + routing) with the status forced
to `candidate`, F6's `Store.rejected` query, and F6's who-may-approve rule. No new module, no LangChain
import.

1. app / #12 -> `Memory.propose(type, fields, *, scope=None, entities=None, evidence=None, approve=False, memory_id=None, user_requested=False)`
2. `schema.check` - the fields, as `add` (ValidationError before any SQL or model call)
3. unless `user_requested`: `Store.rejected(...)` - a rejected version of the same type, scope, owner and
   isolated subjects with the same text or similarity ≥ `reconcile.duplicate` → refused
4. `memory_id` given → amend: the caller's own pending candidate gets version n+1 `candidate`, n archived
5. else `_write` with status `candidate`, or `active` (`reviewed_by = <uid>`) when `approve=True` and the
   caller may approve (F6 AC 13)
6. -> `WriteResult(events=[...], dropped=[...])`; a refusal is one `Dropped` with a reason code, not an exception

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | a write that always waits, whatever the review rule, unless an approver asks otherwise |
| domain | `Dropped.reason` gains code `rejected` (F5 door 3 list grows by one) |
| stored data | nothing to migrate (F6 v2 columns) |
| readers | #12 calls `propose` per new or edited line; F9 docs |

## Surface

None - no HTTP route.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Signature | `propose(type, fields, *, scope=None, entities=None, evidence=None, approve=False, memory_id=None, user_requested=False) -> WriteResult`; `scope` / `entities` / `evidence` as in `add` | PRD L16 has no `scope` / `entities`: a proposal about P-101 must carry P-101 |
| 2. Refusal | `WriteResult(events=[], dropped=[Dropped(content=<fields JSON>, reason="rejected: a reviewer rejected this before (#<memory_id>)")])` | raising: an agent loop reads results, and #12 prints it as a result line |
| 3. Close to rejected | same type, scope, owner (user scope) and isolated subjects (F4 `comparable`), and same text or similarity ≥ `reconcile.duplicate` | a separate threshold setting: one more knob for the same idea as a duplicate |
| 4. Amend | `memory_id` = a memory whose newest version is a `candidate` written by the caller (`created_by == user_id`); otherwise `NotFound` (another user's) or `ValidationError` (not pending) | amending anyone's candidate: an agent could rewrite another user's proposal |

## Criteria

### S1: A proposal waits (P0)

1. WHEN `propose` runs with `approve=False` THEN the memory SHALL be written `candidate`, whatever the review rule; reconcile still applies (a duplicate MERGEs, keeping the target's status)
   - `machine_fact` with `review: false` proposed → `PENDING` candidate (strong case: `add` would be active)
2. WHEN `approve=True` and the caller may approve it (F6 AC 13) THEN it SHALL be written `active` with `reviewed_by = <uid>`; IF the caller may not THEN `Forbidden` naming the role, nothing written
3. The fields SHALL be checked like `add` (`schema.check`, `require:`, keys), raising `ValidationError` before any SQL or model call

### S2: Rejected proposals are refused (P0)

4. IF a rejected version close to the proposal exists (door 3) THEN the result SHALL be the door 2 refusal, nothing written, one embed call and no chat model call
   - Simulation S3 #2: M10 (`machine_fact vibration ...`, rejected) proposed again on P-101 → refused; the same text on P-102 → written (different subjects)
5. WHEN `user_requested=True` THEN the proposal SHALL be written as in S1 even when close to a rejected one
6. A dismissed flag (F6: `archived`) SHALL never refuse a proposal

### S3: Correct your own pending candidate (P1)

7. WHEN `memory_id` names the caller's own pending candidate THEN version n+1 `candidate` SHALL be written with the new fields and n archived, event `UPDATE`
8. IF `memory_id` is another user's candidate THEN `NotFound`; IF its newest version is not a candidate THEN `ValidationError("only a pending candidate can be corrected")`

## Out of scope

| Excluded | Why |
| --- | --- |
| `examples/maintenance/middleware.py`, `tools.py` (examples 3, 4) | superseded by #13 (issue #7 scope change) |
| Any LangChain or deepagents import | N1; #13 owns the deepagents backend |
| Flags (a line nobody said) | #12: `propose` stores memories, a flag is not one (F6 door 4) |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Scope of F7 | `propose` only, examples dropped | issue #7 scope change; #12 reuses the rules | n |
| Order | after F6, before #12 | F7 needs F6's routing and `Store.rejected`; #12 needs `propose` | n |
| `created_by` of a proposal | the caller's `user_id` (`agent_id` kept in its column) | AD-020: plain id for non-edits; `user:` is reserved for a person's `update` | n |

**Open questions**: the scope decision at the top.

## Sources

- [Issue #7 F7: Agent integration](https://github.com/jooaobrum/memhub-lite/issues/7) - binding - "Done when", scope change (superseded by #13, P2)
- [Issue #12](https://github.com/jooaobrum/memhub-lite/issues/12) - binding - result lines `pending review`, `refused: a reviewer rejected this before`
- [memhub-lite PRD / TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH) (read 2026-11-23) - binding - L3, L16, Public API
- `.specs/features/review/plan.md` (F6) - binding - review rule, `Store.rejected`, who may approve

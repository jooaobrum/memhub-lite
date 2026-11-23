# F15: Keyword-only memory (no embedder)

**Approved**: 2026-11-23 - user: "the idea is to switch off the embedding, it can be None or start with None and I dont add embedder in the client. the keyword search is via grep for example on the backend. so add this and plan the refactor". Decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

`Memory(...)` refuses to start without an embedder, and every write, search, merge and rejected-repeat check calls it.
A team that starts with the deepagents backend reads pages and `grep`s them as text, so it needs no vectors, yet it
must provision an embedding deployment first.

When this ships, `Memory(db=, llm=)` with no `embedder` works. Nothing is embedded, `search` is keyword-only,
merges and refusals go by text, and an embedder can be added later without migrating.

## Shape

1. `Memory.__init__(db, llm, embedder=None, ...)` - the embedder is checked only when given
2. `Memory._embed` → None with no embedder; `store.vector_text(None)` → SQL NULL, so every similarity is NULL / None
3. `search.run(vector=None)` → no vector leg; the keyword leg always runs and keeps every keyword (no `MAX_DF` cut)
4. `reconcile.decide` → a None similarity means no similarity merge or judge; same text and keyed slots unchanged
5. `Memory._rejected` → same text only when the similarity is None
6. `Store.vector_leg` → `embedding IS NOT NULL`, so rows stored before an embedder was added never break it

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Constructor | `Memory(db, llm, embedder=None, judge=None, config=None)` | a config flag `embeddings: false`: the user asked "I dont add embedder in the client" |
| 2. Stored vector | NULL in the existing `embedding` column; pgvector is still required | a schema without the column: turning vectors on later would need a migration |

## Criteria

1. `Memory(db=, llm=)` SHALL start, and every write (`add`, `propose`, `approve(fields=)`, `update`, `write_page`) SHALL store a NULL vector and make no embed call
2. `search` with no embedder SHALL return keyword hits only (`matched_by="keyword"`, `similarity=None`), keep every keyword however common, and raise `ValidationError` for `hybrid=False` before any SQL; `widen=True` tiers work the same
3. With no embedder, only the same text (trimmed, case-folded) SHALL merge, keyed slots SHALL update as before, and a proposal SHALL be refused as a rejected repeat only on the same text
4. The deepagents backend SHALL work unchanged: `write_file` saves, a repeat on another machine widens, `grep` finds the lines
5. After an embedder is added, rows without a vector SHALL be found by keyword (similarity None) and skipped by the vector leg, and the same text SHALL still merge into them

## Out of scope

| Excluded | Why |
| --- | --- |
| A keyword index (`tsvector` / `pg_trgm`) | the user's keyword search is the backend's `grep` over pages; `Memory.search` keeps its scan |
| Back-filling vectors for old rows | not asked; they stay findable by keyword |
| Dropping the pgvector requirement | door 2 |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Common keywords | keyword-only search keeps every keyword (no `MAX_DF` = 0.5 cut) | a filter narrowing to P-101's rows that all hold E47 found nothing (seen building C3) | n |
| `hybrid=False` | `ValidationError` with no embedder | it means vector-only; failing early beats an empty answer | n |
| `llm` | still required | the line check (F10) and extraction need it | n |
| STATE.md | these rows go in STATE.md once the F14 session's uncommitted edit there lands | the file holds another session's change in this worktree | n |

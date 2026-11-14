# F1: Memory on your own Postgres

**Approved**: 2026-11-14 - user: "approve"

## Problem

An app that already has a psycopg pool on Azure Postgres and LangChain models has no small way to
store typed, versioned memory in that database. Full memhub does it, but it takes about 12,500 lines,
9 runtime dependencies and 9 extras, and it opens its own connections, builds its own models and
needs `memhub init` before first use. The source gives no measured cost beyond those sizes (PRD
"Problem and goal").

When this ships, a developer installs memhub-lite from the repo and writes
`Memory(db=pool, llm=..., embedder=...)`. Its tables appear in their database and the pool stays open.
`scope(...).add("text")`, `get` and `history` work, a call missing an id fails before touching the
database, and `memhub.yaml`, `MEMHUB_*` env and code settings layer in that order. Every later
feature (F2-F9) builds on this.

## Shape

The code is copied from full memhub and cut down, not written fresh: `CallContext.of` (required
ids), `MemoryEvent` / `AddResult` (renamed per AD-002), the settings layering in `settings.py`, the
Postgres DDL and advisory-lock bootstrap in `storage/postgres.py`, and `tests/fakes.py`. Every rule
that changes an outcome (id checks, settings precedence, version compare, row visibility) runs in
`memory.py`, `config.py` or `store.py`. pytest reaches all three against a real Postgres.

1. app -> `Memory.__init__` (new, `memory.py`) - duck-types `db` (a `psycopg.Connection`, or any
   object with a callable `.connection()`), `llm` (`with_structured_output`) and `embedder`
   (`embed_query`), else `TypeError`; resolves `Settings`
2. `config.resolve` (new, `config.py`) - defaults < `memhub.yaml` < `MEMHUB_*` env < `config=` dict,
   validated by pydantic; hands `table_prefix` and `embedding_dim` on
3. `Store.bootstrap` (new, `store.py`) - one borrowed connection and one transaction under
   `pg_advisory_xact_lock(prefix)`: reads `{p}_meta.schema_version`, refuses a newer version, applies
   the DDL and upgrade steps, writes version 1 (doors 3, 4)
4. app -> `Memory` (door 7) - scope(...) runs `CallContext.of`, refuses a missing id, returns a
   bound client
5. `Memory` (door 7) - add(text) calls `embedder.embed_query` once, then `Store` (door 3) persists a
   `{p}_memory` row at version 1 -> out: `WriteResult` (door 2)
6. `Memory` (door 7) - get(id) / history(id) ask `Store` for the active version / every version,
   with the visibility predicate in the SQL -> out: `Record` / `list[Record]` (door 5)

```mermaid
sequenceDiagram
    participant App
    participant M as Memory (memory.py)
    participant C as config.py
    participant S as Store (store.py)
    participant PG as Postgres (app's pool)
    App->>M: 1. Memory(db, llm, embedder, config)
    M->>C: 2. resolve(config)
    C-->>M: Settings(table_prefix, embedding_dim, ...)
    M->>S: 3. bootstrap()
    S->>PG: 3. lock, version check, CREATE ... IF NOT EXISTS, version row
    App->>M: 4. scope(workspace_id, user_id, run_id)
    App->>M: 5. add("text")
    M->>M: 5. embedder.embed_query(text)
    M->>S: 5. insert(row)
    S->>PG: 5. INSERT {p}_memory
    M-->>App: 5. WriteResult(events, dropped)
    App->>M: 6. get(id) / history(id)
    M->>S: 6. active / versions (visibility in WHERE)
    S-->>App: 6. Record / list[Record]
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| domain | nothing - the repo holds only `.gitignore`; no term exists yet |
| stored data | nothing to migrate - new tables under a new prefix. An app's other tables are never touched |
| readers | none today. F2-F9 read the `{p}_memory` columns and the version row this lays down |

```mermaid
erDiagram
    MEMORY_VERSION }o--|| MEMORY : "is a version of (memory_id)"
    META ||--o{ MEMORY_VERSION : "records the schema of"
```

New: `{p}_memory` (one row per version; `memory_id` groups the versions of one memory) and
`{p}_meta` (`schema_version`, `embedding_dim`). One-way constraints: `(memory_id, version)` unique;
`embedding vector(embedding_dim)`; `scope` and `status` checked against fixed sets (door 3).

```mermaid
stateDiagram-v2
    [*] --> NoTables
    NoTables --> V1 : Memory(...) creates tables, writes schema_version 1
    Older --> V1 : Memory(...) applies upgrade steps in one transaction
    V1 --> V1 : Memory(...) again - no change
    Newer --> Refused : Memory(...) raises SchemaError, nothing written
```

## Surface

None - no HTTP route or webhook. The public Python API (constructor, `scope`, `add`, `get`,
`history`, their arguments, results and errors) is consumed outside, so it is pinned as Landing
door 7. Roles are trusted from the caller (PRD out of scope).

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Package and dependencies | `src/memhub_lite/`, distribution `memhub-lite`, hatchling, `requires-python = ">=3.11"`, `dependencies = ["pydantic>=2.6", "psycopg>=3.1", "pyyaml>=6.0"]` (AD-001) | import name `memhub`: blocks installing beside full memhub |
| 2. Write result contract | `WriteResult(events: list[Event], dropped: list[Dropped])`; `Event(id: str, version: int, event: Literal["ADD","UPDATE","MERGE","PENDING","CONFLICT"], status: Literal["active","candidate","archived","rejected"], type: str, scope: Literal["user","workspace"], content: str)`; `Dropped(content: str \| None, reason: str)` (AD-002) | flat single-write result: a second shape for `infer=True` |
| 3. Tables | `{p}_memory(id uuid pk, memory_id uuid, version int, type text, scope text check in (user, workspace), workspace_id text, user_id text, status text check in (active, candidate, archived, rejected), content text, payload jsonb, entities jsonb default '[]', areas text[] default '{}', evidence jsonb default '[]', embedding vector(<embedding_dim>), run_id text, agent_id text, created_by text, observed_at timestamptz, created_at timestamptz default now(), unique (memory_id, version))`; `{p}_meta(key text pk, value jsonb)`; indexes: HNSW `vector_cosine_ops` on `embedding` (only when `embedding_dim <= 2000`), GIN on `entities`, btree on `(workspace_id, user_id, status)` and on `(memory_id)` | full memhub's tables and migrations folder: carries columns for dropped steps and a framework D8 removes |
| 4. Schema version and upgrades | `{p}_meta` row `('schema_version', 1)` and `('embedding_dim', <n>)`; `SCHEMA_VERSION = 1`; `UPGRADES: dict[int, list[str]]` holds the steps to reach each version, applied for every version above the stored one in one transaction, under `pg_advisory_xact_lock(hashtextextended('memhub_lite:' \|\| prefix, 0))`; a stored version above `SCHEMA_VERSION` raises `SchemaError` (AD-005) | a migrations framework (D8); DDL in the app's first call: hides schema errors until a request |
| 5. Read record and errors | `Record` (pydantic): `id` (memory_id), `version`, `type`, `scope`, `status`, `content`, `payload`, `entities`, `areas`, `evidence`, `workspace_id`, `user_id`, `run_id`, `agent_id`, `created_by`, `observed_at`, `created_at` - no `embedding`. Errors: `MemhubError(Exception)`; `ValidationError(MemhubError, ValueError)`; `ConfigError(MemhubError)`; `SchemaError(MemhubError)`; `NotFound(MemhubError, LookupError)`, all exported from `memhub_lite` | a plain dict (full memhub): no shape for apps to bind to; pydantic's `ValidationError` name: apps could not tell a memhub refusal from their own model errors |
| 6. Env layer syntax | `MEMHUB_` + the key path in upper case joined by `__` (`MEMHUB_RECONCILE__DUPLICATE=0.9`); each value parsed as a YAML scalar (`0.9` -> float, `true` -> bool, `[a, b]` -> list) | strings only: `embedding_dim` and nested floats would fail validation |
| 7. Public API signatures | `Memory(db, llm, embedder, judge=None, config=None)`; `Memory.scope(workspace_id, user_id, run_id, agent_id=None, roles=()) -> ScopedMemory`; `add(data, *, type=None, scope="user") -> WriteResult`; `get(id) -> Record`; `history(id) -> list[Record]` (oldest first); unscoped, each method also takes `workspace_id`, `user_id`, `run_id`, `agent_id=None`, `roles=()` as keywords. Raises: `TypeError` (wrong `db` / `llm` / `embedder`), `ConfigError`, `SchemaError`, `ValidationError`, `NotFound` | an `infer=` / `entities=` / `evidence=` placeholder now: each arrives with its feature and its tests (F4, F5) |

- Nothing else in this change is hard to reverse

## Criteria

### S1: Installed and bootstrapped on the app's own Postgres (P0)

A clean install creates its tables on the app's pool, keeps the pool open, and imports nothing else.

**Acceptance Criteria**

1. WHEN `memhub-lite` is installed from the repo (`pip install .`) into a clean venv THEN `from memhub_lite import Memory, WriteResult, Event, Dropped, Record, MemhubError, ValidationError, ConfigError, SchemaError, NotFound` SHALL succeed, and the installed distribution's `Requires-Dist` SHALL name exactly `pydantic`, `psycopg` and `pyyaml`
2. WHEN `memhub_lite` is imported and `Memory(...)`, `add`, `get` and `history` run in a fresh interpreter THEN `sys.modules` SHALL contain none of `psycopg_pool`, `pgvector`, `langchain_core`, `langchain`
   - the test's own pool is a duck-typed object with `.connection()`, not `psycopg_pool`, so the check is not polluted
3. WHEN `Memory(db=pool, llm=, embedder=)` is constructed on a database with no tables under its `table_prefix` THEN the system SHALL create `{p}_memory` and `{p}_meta` with the indexes of door 3, and `{p}_meta` SHALL hold `schema_version = 1` and `embedding_dim = <setting>`
   - prefix `t_abc` → `t_abc_memory`, `t_abc_meta`; a table `other_memory` that already exists is unchanged
4. WHEN `Memory(...)` is constructed again on a prefix already at version 1 THEN the system SHALL raise nothing and change no row: the count in `{p}_memory` and the version row stay the same
   - two `Memory(...)` built at once from two threads on an empty prefix → both succeed, one table set (strong case)
5. IF `db` is neither a `psycopg.Connection` nor an object with a callable `connection` attribute THEN `Memory(...)` SHALL raise `TypeError` naming the accepted types, before any SQL
   - a DSN string → `TypeError`; `None` → `TypeError`; a `psycopg.AsyncConnection` → `TypeError` (strong case: it has a `connection`-like API but is async); a duck pool → accepted
6. IF `llm` has no callable `with_structured_output`, or `embedder` has no callable `embed_query`, THEN `Memory(...)` SHALL raise `TypeError` naming the argument, before any SQL
7. The system SHALL never close the `db` it is given: after construction, `add`, `get` and `history`, a passed pool still hands out a working connection and a passed `Connection` has `closed == False`; `Memory` has no `close` method
8. WHILE the app's `Connection` is inside a transaction it opened, WHEN `add` runs THEN the row SHALL be written inside that transaction: the app's rollback removes it, the app's commit makes it visible to a second connection
   - with an autocommit `Connection` the row is visible to a second connection as soon as `add` returns
9. IF `table_prefix` does not match `^[a-z][a-z0-9_]{0,39}$` THEN `Memory(...)` SHALL raise `ConfigError` naming the key, before any SQL
   - `memhub_backfill` → accepted; `Plant_A` → `ConfigError`; `memhub; drop table x` → `ConfigError`; a 41-character prefix → `ConfigError` (strong case: Postgres would silently truncate an identifier past 63 bytes)

### S2: Schema version: older upgraded, newer refused (P1)

Rows stay safe across package versions.

**Acceptance Criteria**

10. IF `{p}_meta.schema_version` is below 1 THEN `Memory(...)` SHALL apply the upgrade steps in one transaction and set it to 1, keeping every stored row
    - stored version 0, the `evidence` column dropped, one memory row present → after `Memory(...)` the column exists, the row is still there with its `content`, version is 1
11. IF `{p}_meta.schema_version` is above 1 THEN `Memory(...)` SHALL raise `SchemaError` naming the stored version and the version this package supports, and SHALL run no DDL
    - stored version 2 → `SchemaError` containing `2` and `1`; afterwards the version row still says 2 and no table or index was added
12. IF `{p}_meta.embedding_dim` differs from the setting `embedding_dim` THEN `Memory(...)` SHALL raise `SchemaError` naming both values
    - stored 1536, setting 16 → `SchemaError`; stored 16, setting 16 → accepted
13. IF the embedder returns a vector whose length is not `embedding_dim` THEN `add` SHALL raise `ConfigError` naming both lengths and write no row

### S3: Write and read through scope() (P0)

`add("text")`, `get` and `history` work for a bound user and show nothing outside their reach.

**Acceptance Criteria**

14. WHEN `m = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id="ticket-881")` calls `m.add("Pump P-101 runs at 7 mm/s")` THEN it SHALL return `WriteResult(events=[Event(event="ADD", status="active", version=1, type="fact", scope="user", content="Pump P-101 runs at 7 mm/s", id=<uuid string>)], dropped=[])`, and one `{p}_memory` row SHALL hold that `memory_id`, `payload == {"content": ...}`, an embedding of `embedding_dim` floats, `workspace_id`, `user_id`, `run_id`, `created_by == "tech-42"` and the scope's `agent_id`
15. WHEN `add` runs with `data` as a `str` or `{"content": str}` THEN the system SHALL call `embedder.embed_query` exactly once and the chat model zero times
16. The system SHALL return no embedding: no attribute of `WriteResult`, `Event` or `Record`, and no key of their `model_dump()`, is named `embedding` or holds a list of floats
17. WHEN `add(text, scope="workspace")` runs THEN it SHALL return one event with `event == "PENDING"` and `status == "candidate"`
18. IF `add` is given an empty or whitespace-only text, a dict with any key other than `content`, a list, or a `type` other than `None` / `"fact"` THEN it SHALL raise `ValidationError` before any embed call or SQL
    - `""` → error; `"  "` → error; `{"content": "x", "cause": "y"}` → error; `type="fix"` → error naming `fix` (types arrive in F2); `type="fact"` → accepted
19. WHEN `m.get(id)` runs on a memory the caller may see THEN it SHALL return its active version as a `Record`, with the fields of door 5 equal to what `add` stored
20. WHEN `m.history(id)` runs THEN it SHALL return every version of that memory, every status included, ordered by `version` ascending
    - versions 1 (`archived`) and 2 (`active`) seeded through `Store` → `[1, 2]` with both statuses
21. IF the id is unknown, not a UUID, in another workspace, or another user's `user`-scope memory THEN `get` and `history` SHALL raise `NotFound` with the same message in every case
    - another user's `workspace`-scope active memory in the same workspace → returned (strong case: visibility is by scope, not only by owner)
22. IF a memory has no `active` version THEN `get` SHALL raise `NotFound` and `history` SHALL still return it
    - a `workspace`-scope `add` (candidate) → `get` raises, `history` returns one version

### S4: Required ids on every call (P0)

No call reaches the database without knowing who it is for.

**Acceptance Criteria**

23. IF `workspace_id`, `user_id` or `run_id` is `None`, empty or whitespace-only THEN `scope(...)` SHALL raise `ValidationError` naming every missing id
    - `run_id=None` only → the message names `run_id` and not the others; `user_id="  "` and `run_id=""` → both named; `user_id=42` → accepted as `"42"`
24. WHEN `add`, `get` or `history` is called on `Memory` without `scope()` THEN it SHALL take `workspace_id`, `user_id` and `run_id` as keyword arguments, and IF one is missing THEN raise `ValidationError` before any SQL and before any model call
    - proven with a `db` spy that counts executed statements after construction (0) and an embedder spy (0 calls)
25. WHEN called unscoped with all three ids THEN `add`, `get` and `history` SHALL return what the same call through `scope()` returns

### S5: Settings from yaml, env and code (P0)

Behaviour settings layer predictably and never hold a connection or secret.

**Acceptance Criteria**

26. The system SHALL resolve settings as defaults < memhub.yaml < `MEMHUB_*` env < `config=` dict
    - `table_prefix`: yaml `a` → `a`; plus env `MEMHUB_TABLE_PREFIX=b` → `b`; plus `config={"table_prefix": "c"}` → `c`; none of them → `memhub`
27. WHEN an env name is `MEMHUB_` plus a key path joined by `__` THEN its value SHALL be parsed as a YAML scalar and set that nested key
    - `MEMHUB_RECONCILE__DUPLICATE=0.9` → `settings.reconcile.duplicate == 0.9` (a float); `MEMHUB_EMBEDDING_DIM=16` → `16` (an int)
28. WHEN `config` is `None` THEN the system SHALL read ./memhub.yaml from the working directory when it exists, else use defaults; WHEN `config` is a path THEN it SHALL read that file; WHEN `config` is a dict THEN it SHALL read ./memhub.yaml (or the dict's `config_file`) beneath it (AD-003)
29. IF `config` names a path that does not exist THEN `Memory(...)` SHALL raise `ConfigError` naming the path; a missing ./memhub.yaml under `config=None` is not an error
30. IF a key in memhub.yaml or the `config=` dict is not a known setting THEN the system SHALL raise `ConfigError` naming the key and its layer
    - `db:`, `dsn:`, `password:` → refused, so no connection or secret can live in the yaml (L6); `tabel_prefix:` → refused
31. IF a setting fails validation in any layer THEN the system SHALL raise `ConfigError` naming the key, the layer and the value
    - `MEMHUB_EMBEDDING_DIM=abc` → `ConfigError` naming `embedding_dim` and `env`

### S6: Tests on a real Postgres with fake models (P1)

**Acceptance Criteria**

32. WHEN the test suite runs with `$MEMHUB_TEST_DSN` set THEN it SHALL use that database; with it unset it SHALL start a `pgvector/pgvector:pg17` Docker container; each test SHALL use its own `table_prefix`; with neither available the run SHALL fail with a message naming both options, not skip
33. The test suite SHALL make no network model call: the chat and embedding models are the fakes ported from full memhub's `tests/fakes.py`

## Out of scope

| Excluded | Why |
| --- | --- |
| `search`, `get_all`, `update`, `delete`, `delete_all` | F3 |
| `memory.md`, declared types, `type=` other than `fact`, `entities=`, `evidence=` | F2 (types), F4 (subjects); the columns exist now |
| `add(messages, infer=True)`, `thread_id`, the pipeline | F5 |
| `{p}_runs` (per-thread watermark) | F5 creates it as a schema upgrade, where its key is decided; F1 proves the upgrade path |
| Review rule, `queue`, `approve`, `reject`, `promote`, `reviewed_by`, a role check on `scope="workspace"` | F6; F1 always writes a workspace add as a candidate |
| `propose`, `check_fields` | F2 / F7 |
| Async API, HTTP API, a review UI, auth | PRD out of scope |
| `${VAR}` interpolation in yaml, `database_schema` | issue #1 lean rules |
| Azure Entra pool recipe and README | F9 (example 1) |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Settings F1 declares | every key in the PRD's `memhub.yaml` block with its default (`memory`, `table_prefix: memhub`, `embedding_dim: 1536`, `review`, `roles.approve`, `reconcile.*`, `search.*`), validated now and used by later features | criteria 27 and 30 need nested and unknown keys; a later feature adds keys, it doesn't move them | n |
| Unknown `MEMHUB_*` env names | ignored, not refused | `MEMHUB_TEST_DSN` and app env share the prefix; yaml and dict typos are still refused (criterion 30) | n |
| Transaction on a borrowed `Connection` | every memhub write runs in `conn.transaction()`: its own commit on an idle connection, a savepoint inside the app's open transaction (criterion 8) | full memhub AD-004; PRD L2 and the risk row "memhub holds a connection for one transaction only" | n |
| A pool | `with db.connection() as conn:` per call, one transaction, returned to the pool | dependencies table: "any object with `.connection()` is accepted" | n |
| The pgvector extension | bootstrap runs `CREATE EXTENSION IF NOT EXISTS vector`; if Postgres refuses, the error comes back as `SchemaError` naming the extension | Azure needs the extension allow-listed; the app's role may not create it | n |
| HNSW above 2,000 dims | no vector index when `embedding_dim > 2000` (pgvector's HNSW limit); search scans exactly | `text-embedding-3-large` is 3,072 dims and must not fail bootstrap | n |
| `get` on a candidate | `NotFound`; `history` shows it | PRD: `get(id)` is "one active memory"; `queue()` (F6) lists candidates | n |
| `roles` in F1 | stored on the context, checked nowhere yet | approve and reject arrive in F6 | n |
| `judge` | accepted and kept, defaults to `llm`, unused in F1 | L1 signature | n |
| Construction runs SQL | yes - the issue's "creates its tables" means at `Memory(...)` (AD-005) | issue #1; full memhub's explicit `init()` does not carry over | y |

**Open questions:** none - all resolved or logged above.

## Differences from the source

None - no capture or design binds this feature; the binding sources are issue #1 and the PRD/TDD text.

## Sources

- [Issue #1 F1: Memory on your own Postgres](https://github.com/jooaobrum/memhub-lite/issues/1) - binding - scope and "Done when"
- [memhub-lite PRD / TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH) (read 2026-11-14) - binding - L1, L2, L4, L5, L6, L14, N1, N4, data model, config, dependencies, D2, D4, D8
- full memhub `main` (`src/memhub/memory.py`, `settings.py`, `storage/postgres.py`, `tests/fakes.py`) - non-binding - code to copy and cut down

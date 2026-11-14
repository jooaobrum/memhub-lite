# F1: Memory on your own Postgres - checks

Mutations: 3
Build: `uv run ruff check src tests`; `uv run python -m compileall -q src`
Plan: `.specs/features/memory-on-postgres/plan.md`

## Intent

33 checks in 6 slices · 7 one-way doors · 0 open

## Checks

### S1 - Installed and bootstrapped on the app's own Postgres

**C1** - A clean `pip install .` imports `Memory`, `WriteResult`, `Event`, `Dropped`, `Record`, `MemhubError`, `ValidationError`, `ConfigError`, `SchemaError`, `NotFound` from `memhub_lite`, and `Requires-Dist` names exactly `pydantic`, `psycopg`, `pyyaml` (AC 1)
Proof: `uv run pytest tests/test_packaging.py -k "clean_install_exports_and_three_dependencies"`

**C2** - After `Memory(...)`, `add`, `get`, `history` in a fresh interpreter, `sys.modules` holds none of `psycopg_pool`, `pgvector`, `langchain_core`, `langchain` (AC 2)
Proof: `uv run pytest tests/test_packaging.py -k "no_forbidden_modules_after_calls"`

**C3** - `Memory(...)` on a prefix with no tables creates `{p}_memory`, `{p}_meta` and the 4 indexes of door 3, writes `schema_version = 1` and `embedding_dim`, and leaves an existing `other_memory` table unchanged (AC 3)
Proof: `uv run pytest tests/test_store.py -k "bootstrap_creates_tables_indexes_and_version"`

**C4** - A second `Memory(...)` on a version-1 prefix raises nothing and changes no row count or version (AC 4)
Proof: `uv run pytest tests/test_store.py -k "bootstrap_twice_is_noop"`

**C5** - Two `Memory(...)` built at once from two threads on an empty prefix both succeed and leave one table set (AC 4)
Proof: `uv run pytest tests/test_store.py -k "concurrent_bootstrap"`

**C6** - `db` given as a DSN string, `None` or a `psycopg.AsyncConnection` raises `TypeError` naming the accepted types before any SQL; a duck pool and a `psycopg.Connection` are accepted (AC 5)
Proof: `uv run pytest tests/test_memory_api.py -k "db_type_check"`

**C7** - An `llm` without `with_structured_output` or an `embedder` without `embed_query` raises `TypeError` naming the argument, before any SQL (AC 6)
Proof: `uv run pytest tests/test_memory_api.py -k "model_type_check"`

**C8** - After construction, `add`, `get`, `history`, a passed pool still hands out a working connection, a passed `Connection` has `closed == False`, and `Memory` has no `close` attribute (AC 7)
Proof: `uv run pytest tests/test_memory_api.py -k "never_closes_db"`

**C9** - Inside the app's open transaction on a `Connection`, the app's rollback removes an added row and the app's commit makes it visible to a second connection; on an autocommit `Connection` it is visible as soon as `add` returns (AC 8)
Proof: `uv run pytest tests/test_memory_api.py -k "borrowed_transaction"`

**C10** - `table_prefix` `memhub_backfill` is accepted; `Plant_A`, `memhub; drop table x` and a 41-character prefix raise `ConfigError` naming `table_prefix` before any SQL (AC 9)
Proof: `uv run pytest tests/test_config.py -k "table_prefix_rule"`

### S2 - Schema version

**C11** - A stored version 0 with the `evidence` column dropped and one row is upgraded in one transaction: the column exists, the row and its `content` are kept, version is 1 (AC 10)
Proof: `uv run pytest tests/test_store.py -k "older_schema_upgraded"`

**C12** - A stored version 2 raises `SchemaError` containing `2` and `1`; afterwards the version row still says 2 and the set of tables and indexes under the prefix is unchanged (AC 11)
Proof: `uv run pytest tests/test_store.py -k "newer_schema_refused"`

**C13** - Stored `embedding_dim` 1536 with setting 16 raises `SchemaError` naming both; 16 with 16 is accepted (AC 12)
Proof: `uv run pytest tests/test_store.py -k "embedding_dim_mismatch"`

**C14** - An embedder returning a vector whose length is not `embedding_dim` makes `add` raise `ConfigError` naming both lengths, and no row is written (AC 13)
Proof: `uv run pytest tests/test_memory_api.py -k "embed_length_mismatch"`

### S3 - Write and read through scope()

**C15** - `scope("plant-a", "tech-42", "ticket-881").add("Pump P-101 runs at 7 mm/s")` returns `WriteResult(events=[Event(event="ADD", status="active", version=1, type="fact", scope="user", content=..., id=<uuid>)], dropped=[])`, and the row holds that `memory_id`, `payload == {"content": ...}`, an embedding of `embedding_dim` floats, the three ids, `created_by == "tech-42"` and the scope's `agent_id` (AC 14)
Proof: `uv run pytest tests/test_memory_api.py -k "add_text_through_scope"`

**C16** - `add` of a `str` and of `{"content": str}` each call `embed_query` exactly once and the chat model zero times (AC 15)
Proof: `uv run pytest tests/test_memory_api.py -k "add_calls_embedder_once"`

**C17** - No attribute of `WriteResult`, `Event` or `Record`, and no key of their `model_dump()`, is named `embedding` or holds a list of floats (AC 16)
Proof: `uv run pytest tests/test_memory_api.py -k "no_embedding_returned"`

**C18** - `add(text, scope="workspace")` returns one event with `event == "PENDING"` and `status == "candidate"` (AC 17)
Proof: `uv run pytest tests/test_memory_api.py -k "workspace_add_is_candidate"`

**C19** - `add` raises `ValidationError` before any embed or SQL for `""`, `"  "`, `{"content": "x", "cause": "y"}`, a list, and `type="fix"` (message names `fix`); `type="fact"` is accepted (AC 18)
Proof: `uv run pytest tests/test_memory_api.py -k "add_input_rule"`

**C20** - `get(id)` returns the active version as a `Record` whose door-5 fields equal what `add` stored (AC 19)
Proof: `uv run pytest tests/test_memory_api.py -k "get_returns_record"`

**C21** - `history(id)` returns every version, every status, ordered by `version` ascending: seeded v1 `archived` and v2 `active` come back as `[1, 2]` with both statuses (AC 20)
Proof: `uv run pytest tests/test_memory_api.py -k "history_orders_versions"`

**C22** - `get` and `history` raise `NotFound` with one identical message for an unknown id, a non-UUID, another workspace's memory and another user's `user`-scope memory; another user's `workspace`-scope active memory in the same workspace is returned (AC 21)
Proof: `uv run pytest tests/test_memory_api.py -k "visibility_rule"`

**C23** - A memory with no `active` version (a workspace candidate) makes `get` raise `NotFound` while `history` returns its one version (AC 22)
Proof: `uv run pytest tests/test_memory_api.py -k "get_candidate_not_found"`

### S4 - Required ids on every call

**C24** - `scope(...)` raises `ValidationError` naming every missing id: `run_id=None` alone names only `run_id`; `user_id="  "` with `run_id=""` names both; `user_id=42` is accepted as `"42"` (AC 23)
Proof: `uv run pytest tests/test_memory_api.py -k "scope_required_ids"`

**C25** - Unscoped `add`, `get` and `history` each missing one of the three ids raise `ValidationError` with 0 statements executed after construction and 0 embedder calls (AC 24)
Proof: `uv run pytest tests/test_memory_api.py -k "unscoped_missing_id_no_sql"`

**C26** - Unscoped `add`, `get` and `history` with all three ids return what the same calls through `scope()` return (AC 25)
Proof: `uv run pytest tests/test_memory_api.py -k "unscoped_equals_scoped"`

### S5 - Settings from yaml, env and code

**C27** - `table_prefix` resolves to `memhub` with no layer, `a` from yaml, `b` with `MEMHUB_TABLE_PREFIX=b` over it, and `c` with `config={"table_prefix": "c"}` over both (AC 26)
Proof: `uv run pytest tests/test_config.py -k "layer_precedence"`

**C28** - `MEMHUB_RECONCILE__DUPLICATE=0.9` sets `settings.reconcile.duplicate` to the float `0.9`, and `MEMHUB_EMBEDDING_DIM=16` sets the int `16` (AC 27)
Proof: `uv run pytest tests/test_config.py -k "env_nested_yaml_scalars"`

**C29** - `config=None` reads `./memhub.yaml` from the working directory when present and uses defaults when absent; `config=<path>` reads that file; `config=<dict>` reads `./memhub.yaml`, or the dict's `config_file`, beneath it (AC 28)
Proof: `uv run pytest tests/test_config.py -k "config_argument_forms"`

**C30** - `config=` naming a missing path raises `ConfigError` naming the path (AC 29)
Proof: `uv run pytest tests/test_config.py -k "missing_config_path"`

**C31** - Unknown keys `db`, `dsn`, `password` and `tabel_prefix` in the yaml or the dict raise `ConfigError` naming the key and its layer; an unknown `MEMHUB_*` env name is ignored (AC 30)
Proof: `uv run pytest tests/test_config.py -k "unknown_keys"`

**C32** - `MEMHUB_EMBEDDING_DIM=abc` raises `ConfigError` naming `embedding_dim`, `env` and `abc` (AC 31)
Proof: `uv run pytest tests/test_config.py -k "invalid_value_names_layer"`

### S6 - Tests on a real Postgres with fake models

**C33** - The Postgres fixture uses `$MEMHUB_TEST_DSN` when set, else starts `pgvector/pgvector:pg17` in Docker; each test gets its own `table_prefix`; with neither available it fails naming both options instead of skipping; the models are the ported fakes, with no network (AC 32, AC 33)
Proof: `uv run pytest tests/test_conftest.py -k "postgres_fixture_rule"`

## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (7) | 1 package C1 · 2 write result C15 · 3 tables C3 · 4 version C11 C12 · 5 record and errors C20 C22 · 6 env syntax C28 · 7 public API C6 C24 C26 | - |
| public exports (10) | `Memory` C1 · `WriteResult` C1 · `Event` C1 · `Dropped` C1 · `Record` C1 · `MemhubError` C1 · `ValidationError` C1 · `ConfigError` C1 · `SchemaError` C1 · `NotFound` C1 | - |
| forbidden modules (4) | `psycopg_pool` C2 · `pgvector` C2 · `langchain_core` C2 · `langchain` C2 | - |
| bootstrap objects, door 3 (6) | `{p}_memory` C3 · `{p}_meta` C3 · HNSW C3 · GIN entities C3 · btree ids/status C3 · btree memory_id C3 | - |
| schema version states (4) | none C3 · same C4 · older C11 · newer C12 | - |
| `Memory(...)` raises (3 types) | `TypeError` C6 C7 · `ConfigError` C10 C30 C31 C32 · `SchemaError` C12 C13 | - |
| `db` kinds, AC 5 (5 examples) | DSN string C6 · `None` C6 · `AsyncConnection` C6 · duck pool C6 · `psycopg.Connection` C6 | - |
| borrowed connection modes, AC 8 (3) | app rollback C9 · app commit C9 · autocommit C9 | - |
| table_prefix rule, AC 9 (4 examples) | `memhub_backfill` C10 · `Plant_A` C10 · injection C10 · 41 chars C10 | - |
| add input rule, AC 18 (6 examples) | `""` C19 · `"  "` C19 · extra key C19 · list C19 · `type="fix"` C19 · `type="fact"` C19 | - |
| add events written in F1 (2) | `ADD` C15 · `PENDING` C18 | - |
| `get` / `history` visibility, AC 21 (5) | unknown C22 · non-UUID C22 · other workspace C22 · other user's user-scope C22 · other user's workspace-scope returned C22 | - |
| required ids (3) x calls (scope, add, get, history) | `scope` C24 · `add` C25 · `get` C25 · `history` C25, each parametrized over `workspace_id`, `user_id`, `run_id` | - |
| settings layers (4) | default C27 · yaml C27 · env C27 C28 · code C27 | - |
| `config=` forms (4) | `None` with file C29 · `None` without C29 · path C29 C30 · dict C29 | - |
| unknown keys, AC 30 (5) | `db` C31 · `dsn` C31 · `password` C31 · `tabel_prefix` C31 · unknown env ignored C31 | - |
| startup config: Postgres for tests (2 assemblies) | `$MEMHUB_TEST_DSN` C33 · Docker C33 | - |

- Claims naming a refusal: C6, C7, C10, C12, C14, C19, C22, C24, C25, C30, C31, C32 - each proof asserts the error type and the named value, and C6, C7, C10, C19, C25 also assert zero SQL statements
- `UPDATE`, `MERGE` and `CONFLICT` are written from F3 on; F1 declares them in the `Event` type only (door 2)
- No other check claims more than the cases its proof exercises

## Swept

- validation: C10, C19, C24, C31, C32
- failure modes: C9, C11, C12, C14
- idempotency: C4
- authorization: C22
- concurrency: C5
- data lifecycle: C11, C20
- dependency failure: C13, C14
- state transitions: C3, C4, C11, C12
- observability: n/a - the PRD names no logging or metrics for F1; errors carry their own messages

## Handoff

- **Settled mid-build:** none
- **Dispatched:** Verifier at `24dcf3f` (2026-11-14), returned: FAIL, 3 findings, all closed in `9f17976`; no screens sub-agent - no capture
- **Boundary:** C1-C33 closed at `24dcf3f`; `check_proofs.py` 35 pass, 0 fail
- **Abandoned:** `[dependency-groups]` in pyproject - the local uv 0.4.20 ignores it; dev tools are under `[tool.uv] dev-dependencies`
- **Walked:** n/a - no screen

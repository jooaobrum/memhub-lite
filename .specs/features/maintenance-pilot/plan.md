# F9: Maintenance pilot on Azure

**Approved**: 2026-11-23 - user: "Read issues 12, 13 and 9, in order. Using tlc spec lean skill, plan it. Auto-approve and start implementation. I'll review just the proofs so pay attention to it." Decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

memhub-lite has every feature of the PRD and the deepagents MVP, but nothing shows a plant how to run it: no example
builds `Memory` from Azure's Entra-authenticated Postgres and Azure OpenAI, the PRD's three Simulation scenarios have
never run end to end as one story, and the README predates pages and the backend. The evidence is issue #9 (and its
"Scope change: deepagents MVP" comment) and the PRD's Simulation tab. The source gives no incident.

When this ships, `examples/maintenance/memory.py` builds the pilot's `Memory` (and its deepagents agent) from an
Entra pool and the app's own Azure OpenAI models, `tests/e2e/test_simulation.py` runs Scenarios 1-3 end to end, a
real-model smoke run of #13 S2, S3, S5 is ready to run on Azure, and the README covers quickstart, the Azure recipe,
the memory.md reference, the examples and the deepagents recipe.

## Shape

No product code changes. Example 1 is new (`memory.py`); the Simulation runs on `Memory` with fake models whose
similarities are pinned to the PRD's; the smoke run reuses example 1 and the #13 backend.

1. app → `entra_connection(credential)` (new, `examples/maintenance/memory.py`) - a `psycopg.Connection` class whose `connect` sets `password` = `credential.get_token("https://ossrdbms-aad.database.windows.net/.default").token`
2. app → `build_memory(pool, llm, embedder, **config)` - `Memory` over the example memory.md
3. app → `build_agent(memory, model)` - `create_deep_agent` with `/memories/` on `MemhubBackend`
4. test → Scenarios 1-3 (`tests/e2e/test_simulation.py`) on the test Postgres; smoke (`tests/smoke/`) opt-in on Azure

## Surface

None - examples and tests only.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Entra connection | `entra_connection(credential) -> type[psycopg.Connection]`, used as `ConnectionPool(..., connection_class=...)`; a fresh token per new connection | a token fixed in the conninfo: it expires within the hour |

- Nothing else in this change is hard to reverse

## Criteria

### S1: Example 1 (P0)

1. `entra_connection(credential)` SHALL give every new connection a fresh Entra token (scope `https://ossrdbms-aad.database.windows.net/.default`) as its password
2. `build_memory(pool, llm, embedder)` SHALL build `Memory` over `examples/maintenance/memory.md` with the models passed in; `build_agent` SHALL put the agent's `/memories/` on it

### S2: Simulation end to end (P0)

3. Scenario 1 (work orders), 2 (technician chat) and 3 (a week later) SHALL run end to end with the PRD's events, statuses, stored M1, merges and search result, where the PRD's own gap fixes (AD-008 keyed `machine_fact`, AD-024 `entities=` as a default) changed a row: S2 C8 is dropped `unknown_key` and S3 #2 has nothing to reject

### S3: Smoke, README, budget (P1)

4. A real-model smoke run of #13 S2, S3 and S5 SHALL exist, opt-in (`MEMHUB_AZURE_SMOKE=1`), on example 1's models
5. The README SHALL cover quickstart, the Azure recipe, the memory.md reference, the examples and the deepagents backend recipe
6. The source SHALL stay within the revised budget: at most 10 modules besides `__init__.py`, at most 3,500 lines, 3 runtime dependencies

## Out of scope

| Excluded | Why |
| --- | --- |
| Running the Simulation and the smoke run on the Azure test database | needs Azure credentials this session does not have; the tests run unchanged there with `MEMHUB_TEST_DSN` (+ `MEMHUB_AZURE_SMOKE=1`) |
| Examples 3 and 4 (middleware, tools) | dropped in F7 (AD-030); the deepagents backend replaces them |
| Product changes for the gaps the Simulation surfaced (see Differences) | each is a product decision; flagged for the user |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Size budget | ≤ 10 modules besides `__init__.py`, ≤ 3,500 lines (3,427 today), 3 runtime deps | issue #9 scope change: "pages.py and extract.py add roughly 600 lines, so revisit the ~2,500 lines / 10 modules target" | n |
| Simulation memory.md | the file the PRD ran on (`tests/fixtures/maintenance_f2.md`), with `roles.approve: maintenance_lead`, `duplicate: 0.92`, `judge_band: [0.80, 0.92]` | the #13 memory.md saves `machine_fact` at once, the PRD's setup makes it wait | n |
| PRD similarities | pinned on the fake embedder (M1 / M5 content on the axis, WO_130 / WO_200 at 0.97, C7 at 0.94, ticket-902 at 0.95, M6 0.48, M7 0.41 to the question) | the PRD gives them as the scenario's inputs | n |
| S3 #7/#8 (ticket-910) | the chat passes `entities=[P-101]` | the S2 profile rows carry P-101 (see Differences 2) | n |

**Open questions:** none blocking - the two differences below are flagged in the PR for a decision.

## Differences from the source

| Source says | Product does | Why |
| --- | --- | --- |
| 1. PRD M1 after step 6: `"run_id": "import-11-14"` | `approve(fields=)` writes the reviewer's run (`review`) | F6 AD-026 writes n+1 with the reviewer's call context; asserted as is, flagged |
| 2. PRD S3 #7/#8: "I moved to day shift" → UPDATE M8; "I handle pumps" → CONFLICT | true only when that chat names P-101 too: `entities=[P-101]` on the S2 chat tagged the profile rows with P-101 (AD-024 fills every entity type a candidate does not name), so a chat with no machine compares the profile with nothing and adds a second `shift` memory | AD-024; pinned by `test_gap_profile_without_machine`, flagged |
| 3. PRD S2 C8 vibration reading → M10 PENDING; S3 #2 reject(M10) | dropped `unknown_key`; nothing to reject | the PRD's own gap fix (keyed `machine_fact`, AD-008) |
| 4. PRD S2 C7: `entities=` forces P-101 | the candidate names no machine, so the default P-101 applies and it merges | the PRD's own gap fix (AD-024) |

## Sources

- [Issue #9 F9](https://github.com/jooaobrum/memhub-lite/issues/9) and its scope-change comment - binding
- [memhub-lite PRD/TDD](https://claude.ai/artifact/FriPxfq4hFmFYrQUfWtrwH), Simulation tab (read 2026-11-23) - binding for the scenarios; Integration examples - binding for the five examples

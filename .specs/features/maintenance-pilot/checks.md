# F9: Maintenance pilot on Azure - checks

Mutations: 8
Build: `uv run ruff check src tests examples`; `uv run python -m compileall -q src`
Plan: `.specs/features/maintenance-pilot/plan.md`

9 checks in 3 slices · 1 one-way door · 0 open

## Checks

### S1 - Example 1

**C1** - `entra_connection(FakeCredential)` connects twice to the test Postgres with a conninfo that has no password; the credential is asked twice, each time for `https://ossrdbms-aad.database.windows.net/.default` (AC 1)
Proof: `uv run pytest tests/test_example_memory.py -k "test_entra_connection_uses_a_fresh_token"`

**C2** - `build_memory` on an Entra connection builds `Memory` with the given models over the example memory.md (types start `safety, machine_fact`) and a `machine_fact` add is active; `build_agent` reads `/memories/team/plant-7/machine/P-101.md` through a real `create_deep_agent`; with `context={plant: plant-9, user: bob}` plant-7's page is `not found` and the folders are `plant-9` and `bob` (AC 2; Verifier finding 13)
Proof: `uv run pytest tests/test_example_memory.py -k "test_build_memory_on_entra_connection or test_build_agent_reads_memory"`

### S2 - Simulation

**C3** - Scenario 1: M1 PENDING v1; WO_130 (same run, 0.97) MERGE M1 v2 candidate; WO_131 (ABC125) a new candidate; WO_132 `not solved` raises naming `outcome`, nothing written; WO_133 machine_fact PENDING; approve(M1, fields) → v3 active, approve(M3) → active; WO_200 (new run, {ABC123}) a new candidate M4. M1 stored as the PRD's JSON: content `XXX -> DSQPODPO -> IODSQOIDIQ; BBBBBB -> 9DSIQJDIJ, torque 45 Nm`, payload, machines {ABC123, ABC124}, evidence WO_123, WO_124, WO_130, `created_by reviewer:lead-03` (run_id: Difference 1); history archived, archived, active; 4 memories (AC 3)
Proof: `uv run pytest tests/e2e/test_simulation.py -k "test_scenario_1"`

**C4** - Scenario 2: one extract call; events in candidate order PENDING fix (M5), PENDING machine_fact model (M6), PENDING machine_fact seal (M7), ADD profile (M8), ADD profile (M9), MERGE M5 v2 (C7, 0.94, same run); dropped `require` (C2) and `unknown_key` (C8, Difference 3); the queue is M5, M6, M7; M6 carries P-101 and the normalised `GRUNDFOS-CR-32` (AC 3)
Proof: `uv run pytest tests/e2e/test_simulation.py -k "test_scenario_2"`

**C5** - Scenario 3: approve M5 (v2), M6, M7; tech-17's chat: MERGE M5 v3 active (0.95, other run, content unchanged, evidence gains the ticket-902 quote), M11 (by its id) a candidate on P-102, M12 ADD; update(M9) UPDATE v2 `created_by user:tech-42`; ticket-910: M8 UPDATE (v1 archived), M9 CONFLICT candidate with v2 kept; `delete_all` for tech-17 erases 1 memory (M12), M11 and M5 v3 stay; tech-55's widened search returns exactly M5, M6, M7 in the subject tier, similarities 0.48 and 0.41 for M6 and M7, never M8, M9, M11 (AC 3)
Proof: `uv run pytest tests/e2e/test_simulation.py -k "test_scenario_3"`

**C6** - Difference 2 pinned: the S2 profile carries P-101; "I moved to day shift" with no machine is a new active `shift` memory beside `night` (AC 3)
Proof: `uv run pytest tests/e2e/test_simulation.py -k "test_gap_profile_without_machine"`

### S3 - Smoke, README, budget

**C7** - The smoke module exists and is skipped without `MEMHUB_AZURE_SMOKE=1` (3 tests: S2, S3, S5) (AC 4)
Proof: `uv run pytest tests/smoke -rs`

**C8** - At most 10 modules besides `__init__.py`, at most 3,500 source lines, runtime dependencies exactly psycopg, pydantic, pyyaml (AC 6)
Proof: `uv run pytest tests/test_example_memory.py -k "test_size_budget"`

### Appended after verification

**C9** - `ConnectionPool(conninfo, connection_class=entra_connection(cred), min_size=2)` opens 2 working connections, each asking for the Postgres Entra scope (door 1; Verifier finding 13)
Proof: `uv run pytest tests/test_example_memory.py -k "test_entra_connection_in_a_pool"`
## Coverage

| Set (size) | Member -> proof | Unproven |
| --- | --- | --- |
| Landing doors (1) | 1 Entra connection C1 | - |
| Scenario rows: S1 (7) | 1-7 C3 | - |
| Scenario rows: S2 (8 candidates) | C1-C8 C4 | - |
| Scenario rows: S3 (9 + search) | 1 C5 · 2 n/a (Difference 3) · 3-9 C5 · search C5 · 7/8 without machine C6 | - |
| README sections (5) | quickstart · Azure recipe · memory.md reference · examples · deepagents recipe: reviewed by hand (no proof command) | README is prose: no automated proof |
| Real-model smoke (3) | S2 S3 S5 C7 (collected and skipped) | not run: needs Azure (plan Out of scope) |

## Swept

- validation: C3 (`require` raises), C4 (drops)
- failure modes: n/a - examples; product failure modes are F1-F13's
- idempotency: n/a here (F8 C-checks)
- authorization: C5 (search never shows another user's profile)
- concurrency: n/a
- data lifecycle: C5 (`delete_all` keeps workspace rows)
- dependency failure: n/a
- state transitions: C3, C5
- observability: n/a

## Handoff

- **Settled mid-build:** Differences 1 and 2 (plan) found by running the Simulation; asserted as the product behaves and flagged for a decision
- **Dispatched:** Verifier (independent sub-agent) at `781b58a` - returned, findings closed at `f9508bd` (see verification.md); finding 12 stays open (AD-042)
- **Boundary:** C1-C8 at `781b58a`, C9 at `f9508bd`
- **Abandoned:** running on the Azure test database (no credentials here)
- **Deviations:** see plan Differences 1-4

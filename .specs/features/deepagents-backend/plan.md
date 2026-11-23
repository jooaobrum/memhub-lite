# F13: deepagents backend (/memories/ on memhub-lite) + e2e

**Approved**: 2026-11-23 - user: "Read issues 12, 13 and 9, in order. Using tlc spec lean skill, plan it. Auto-approve and start implementation. I'll review just the proofs so pay attention to it." Decisions not asked are logged in Assumptions with `Confirmed? = n`

## Problem

A deepagents agent keeps memory as files under `/memories/` with its own tools (`ls`, `read_file`, `grep`,
`glob`, `write_file`, `edit_file`). memhub-lite can render pages (F11) and take a page back (F12), but nothing
connects the two: an app cannot point `/memories/` at memhub-lite, so the agent's memory is files in graph
state, unreviewed and lost per thread. The evidence is issue #13 and memhub PR #43
(`examples/deepagents_backend/memhub_backend.py`, `tests/e2e/test_deepagents_backend.py`). The source gives no
incident.

When this ships, `MemhubBackend(memory, workspace_from=, user_from=)` routed at `/memories/` shows two folders
per caller (`user/<id>/`, `team/<id>/`), every read rendered from the database and every write sent through
`Memory.write_page`; the agent reads the result lines (`saved`, `pending review`, `flag`, `refused`, ...).

## Shape

This reuses `Memory.render` (F11) and `Memory.write_page` (F12) as they are; the backend only maps paths and the
deepagents 0.7 protocol onto them and uses public `memhub_lite` names. pytest reaches it through a real
`create_deep_agent` + `CompositeBackend` with a simulated agent model and a scripted line check.

1. deepagents tool call (`ls`, `read_file`, `grep`, `glob`, `write_file`, `edit_file`) → `CompositeBackend` strips `/memories` → `MemhubBackend` (new, `examples/maintenance/deepagents_backend.py`)
2. `MemhubBackend._ids` - `workspace_from` / `user_from` over `runtime.context`; `run_id` = the thread id; `agent_id = "deepagents"`
3. `MemhubBackend._resolve` - the path inside `user/{user_id}` (personal) or `team/{workspace_id}` (team); anything else → `not found`
4. reads → `Memory.render(rest, personal=)`; `ls` / `grep` / `glob` over every page the README lists
5. writes → `Memory.write_page(rest, text, personal=, edit=, messages=<graph state>)`; `edit_file` applies the replacement to the current page first
6. out: the protocol's result; a write's result lines ride on `WriteResult.path` / `EditResult.path`

```mermaid
sequenceDiagram
    participant G as deepagents agent
    participant C as CompositeBackend
    participant B as MemhubBackend
    participant M as Memory
    G->>C: 1. write_file("/memories/team/plant-7/machine/P-101.md", text)
    C->>B: 1. write("/team/plant-7/machine/P-101.md")
    B->>B: 2-3. ids from runtime.context, folder = team
    B->>M: 5. write_page("machine/P-101.md", text, messages=graph state)
    M-->>B: [PageChange.line]
    B-->>C: 6. WriteResult(path="…\nsaved #…")
    C-->>G: "Updated file /memories/…\nsaved #…"
```

**Changes underneath**

| Front | What changes |
| --- | --- |
| package | a `deepagents` extra (`deepagents>=0.7.41,<0.8`), also in dev. `src/memhub_lite` does not import deepagents |
| example | `examples/maintenance/memory.md` rewritten: no `areas`; entities `machine`, `model` (isolate), `line`, `part` (tag); types in page order `safety`, `machine_fact`, `known_issue`, `fault_code`, `fix`, `profile`, `note` |
| tests | the F2-F8 type tests keep the old file as `tests/fixtures/maintenance_f2.md`; the example's own tests follow the new file |
| readers | F9 pilot (the same backend on Azure) |

## Surface

None - no route; the backend is an example file the app copies. Its constructor is pinned in Landing.

## Landing

| One-way door | Literal shape | Alternative rejected |
| --- | --- | --- |
| 1. Constructor | `MemhubBackend(memory, *, workspace_from, user_from, user_folder="user/{user_id}", team_folder="team/{workspace_id}", roles=None, messages_from=None)` | memhub's `users/{user_id}` default: the issue names `user/` |
| 2. Paths | `/user/<uid>/README.md`, `/user/<uid>/general.md`, `/user/<uid>/<isolate type>/<ID>.md`, same under `/team/<ws>/`; another path → `not found` | — |
| 3. Result lines | `write_file` / `edit_file` tool result = deepagents' own first line, then one line per `PageChange` | a custom tool: issue lean rule "no extra tools" |

- Nothing else in this change is hard to reverse

## Criteria

### S1: Backend protocol (P0)

**Acceptance Criteria**

1. The backend SHALL serve `ls`, `read`, `grep` (literal text over the pages, files and content modes), `glob`, `write`, `edit`, `download_files` over `Memory.render` / `Memory.write_page`; `delete` and `upload_files` SHALL be refused
2. Any path outside the caller's two folders SHALL answer `not found`; a user / workspace id holding `/` or `..`, or two templates naming the same path, SHALL be refused
3. `workspace_from` / `user_from` SHALL read `runtime.context`; `run_id` = the thread id; the quote check SHALL read the conversation from the graph state (`messages_from=` overrides)
4. A write's result lines SHALL reach the agent, including after `CompositeBackend` rewrites `path`
5. Only public `memhub_lite` names SHALL be used, and `src/memhub_lite` SHALL NOT import deepagents

### S2: memory.md (P0)

6. `examples/maintenance/memory.md` SHALL declare the entities and the seven types of issue #13 in page-section order, with no `areas`, and its prompt SHALL list the seven failure modes

### S3: e2e (P0)

7. Scenarios S1-S20 of issue #13 SHALL pass through a real `create_deep_agent` + `CompositeBackend(default=StateBackend(), routes={"/memories/": MemhubBackend})` on the test Postgres, with a simulated agent model and a scripted line check whose queue is empty after every turn; the reviewer is `Memory.queue` / `approve` / `reject`

## Out of scope

| Excluded | Why |
| --- | --- |
| Middleware, extra tools, background saving | issue lean rules |
| A real-model run | F9 (#9 smoke run on Azure) |

## Assumptions

| Assumption | Chosen default | Rationale | Confirmed? |
| --- | --- | --- | --- |
| Refusal text for `delete` / `upload_files` | `memory pages are rebuilt from the database: change lines with edit_file` | the agent should learn what to do instead | n |
| A write to a page that does not exist (new subject) | allowed; `edit_file` on it answers `not found` (nothing to replace) | F12 AC 16 | n |
| `ls` of a folder | the README's pages: `README.md`, `general.md`, and one dir per isolate type that has a page | issue S1 | n |

**Open questions:** none - all resolved or logged above.

## Differences from the source

| Source says | Product does | Why |
| --- | --- | --- |
| memhub: `<area>.md` pages and `users/` | subject pages and `user/` | issue #13, F11 layout |
| memhub e2e: SQLite and Postgres, CLI reviewer | Postgres only, `Memory.queue/approve/reject` | memhub-lite has no SQLite and no CLI |

## Sources

- [Issue #13 F13](https://github.com/jooaobrum/memhub-lite/issues/13) - binding - protocol, folders, memory.md, scenarios S1-S20
- memhub PR #43 `examples/deepagents_backend/memhub_backend.py` and `tests/e2e/test_deepagents_backend.py` (local checkout `chinook`, read 2026-11-23) - binding for the protocol mapping, `_Reported`, graph-state messages, the simulated agent

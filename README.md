# memhub-lite

Reviewed, typed, versioned memory on your app's own Postgres connection and LangChain models. Three runtime
dependencies (`pydantic`, `psycopg`, `pyyaml`); the models are always yours, passed in.

## Quickstart

```python
from memhub_lite import Memory

mem = Memory(db=pool, llm=chat_model, embedder=embeddings)   # creates its tables IF NOT EXISTS
m = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id="ticket-881")
res = m.add("Pump P-101 runs at 7 mm/s")                      # WriteResult(events=[...], dropped=[])
mid = res.events[0].id
m.get(mid)
m.history(mid)

p101 = {"type": "machine", "id": "P-101"}
m.add(chat_messages, infer=True, entities=[p101])              # extract -> ground -> reconcile -> route
m.search("E47 again?", filters={"entities": [p101]}, widen=True)  # machine, then its model, then general
m.update(mid, {"content": "..."}); m.delete(mid); m.delete_all()
```

`db` is a `psycopg.Connection` or any pool with `.connection()`; memhub never opens or closes one. Settings come from
defaults < `memhub.yaml` < `MEMHUB_*` env < `Memory(config={...})`. Every call carries `workspace_id`, `user_id` and
`run_id` (bound once by `scope()`), checked before any SQL or model call.

Every write is reconciled: a duplicate on the same machines merges its evidence, a keyed slot is updated (or raises a
`CONFLICT` when a person set it), and memories on different machines never merge. A value said before the one in force
(an old session backfilled late) is dropped as `stale`, never written over a newer one. Two writers of one slot
reconcile in turn. Every memory has an `owner`: the person who brought it, kept on every version and shown `@user_id`
on team pages (a dream proposal is owned by the reviewer who approves it).

A guess is never team memory: a statement the user hedges ("I guess", "could be", "maybe", ...) is dropped as `guess`
from a conversation and kept as a flag from a team page; in personal memory it is kept as `[inferred]` and cannot be
promoted.

Review: a type's `review:` in memory.md wins, else the project's `review: none | workspace | all` (default
`workspace`). A row let in without a person gets `reviewed_by="auto"`; a `CONFLICT` always waits.

```python
lead = mem.scope(workspace_id="plant-a", user_id="lead-03", run_id="review", roles=["approver"])
for rec in lead.queue():                          # candidates and flags you may review, oldest first
    lead.approve(rec.id, fields={...})            # or lead.approve(rec.id) / lead.reject(rec.id)
m.promote(note_id)                                # share your own note with the workspace (waits for review)
m.propose("fix", fields, entities=[p101])         # always waits; refused if a reviewer rejected it before
m.add(messages, infer=True, thread_id=session)    # a thread is extracted once: a re-run writes nothing
```

## Azure recipe

Azure Database for PostgreSQL (13+, UTF-8, `CREATE EXTENSION vector` allowed) with Microsoft Entra authentication, and
the app's Azure OpenAI deployments. No password is stored: each new connection asks Entra for a token
(`examples/maintenance/memory.py`).

```python
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings
from psycopg_pool import ConnectionPool

credential = DefaultAzureCredential()
pool = ConnectionPool("host=myserver.postgres.database.azure.com dbname=maintenance user=<entra user> sslmode=require",
                      connection_class=entra_connection(credential))   # the token is the password
token = get_bearer_token_provider(credential, "https://cognitiveservices.azure.com/.default")
mem = Memory(db=pool, llm=AzureChatOpenAI(azure_deployment="gpt-4o", azure_ad_token_provider=token),
             embedder=AzureOpenAIEmbeddings(azure_deployment="text-embedding-3-small", azure_ad_token_provider=token),
             config={"memory": "memory.md", "embedding_dim": 1536})
```

The app installs `azure-identity`, `langchain-openai` and `psycopg-pool` itself. Pass the models as they are: memhub
asks for structured output by function calling (OpenAI's default strict json_schema mode refuses its free-form fields).

A reasoning deployment (`gpt-5.x` / `gpt-6.x`, e.g. `gpt-5.6-luna`) refuses function tools on Chat Completions: memhub
then asks its own calls through the Responses API, on a copy of your `AzureChatOpenAI` / `ChatOpenAI`, and keeps that
route. Use an `api_version` that has the Responses API (else Azure's error is raised as is). Two things stay yours:
create the model without `temperature` (such models refuse it), and, for an agent you build on it (deepagents), with
`use_responses_api=True`. `examples/maintenance/memory.py` does both when `CHAT_REASONING=1`.

## memory.md reference

One file declares what may be remembered: YAML front matter, then the extraction prompt.

```yaml
---
review: workspace          # none | workspace | all (or set it in memhub.yaml, not both)
entities:
  machine: isolate         # an isolate type is a subject: never merged across ids, one page per id
  model: isolate
  part: tag                # a tag is carried and filtered on, nothing more
types:                     # in page-section order
  fix:
    content_template: "{symptom} -> {steps}"
    fields: {symptom: str, steps: "list[{cause: str, action: str}]", parts: list[str]?, outcome: str}
    require: {outcome: solved}     # trimmed, case-folded match
    scopes: [workspace]
    review: true
  machine_fact:
    content_template: "{key}: {value}"
    keyed: true                    # one slot per key and subjects; an unknown key is refused
    keys: {model: "make and model", seal: "mechanical seal"}
    scopes: [workspace]
  note: "{content}"                # short form: the template declares the fields
areas: {pumps: Centrifugal pumps}  # optional; a type with `area: required` needs one
---
Maintenance assistant. Keep a `fix` only when ...
```

A field type is `str`, `int`, `float`, `bool`, `list[str]`, `list[int]` or, in `fields:` only, `list[{a: str, b:
int?}]`; a trailing `?` makes it optional. A type's options are `fields`, `content_template`, `review`, `scopes`,
`keyed`, `keys`, `area`, `require`. A plain-text `add("text")` is type `fact`. Subject ids are normalised everywhere:
`p 205`, `p_205` and `P-205` are one machine. See `examples/maintenance/memory.md`.

## Pages and the deepagents backend

Memory read as files, rebuilt from the database on every read, and written back line by line.

```python
page = m.render("machine/P-101.md")              # README.md, general.md or <isolate entity type>/<id>.md
m.render("README.md", personal=True)              # the caller's own memories; the team folder is the default
changes = m.write_page("machine/P-101.md", text, messages=chat)   # one PageChange per changed line
[c.line for c in changes]   # saved #ab12cd34: ... · pending review: ... · widened #...: also P-107 · flag: ...
```

A new or edited line needs the user's own words in `messages` (one `check_line` model call per line), else it is kept
as a flag for a reviewer. A line repeating a memory of another machine widens that memory (never a copy); removing a
shared line takes only this page's machine off it. A whole-page write whose stamp is out of date is refused.

A deepagents agent gets this as its `/memories/` (`pip install memhub-lite[deepagents]`):

```python
backend = CompositeBackend(default=StateBackend(), routes={"/memories/": MemhubBackend(
    memory, workspace_from=lambda ctx: ctx["plant"], user_from=lambda ctx: ctx["user"])})
agent = create_deep_agent(model=AzureChatOpenAI(...), backend=backend)
agent.invoke({"messages": [...]}, context={"plant": "plant-7", "user": "anna"})
```

The agent sees `/memories/user/<id>/` and `/memories/team/<plant>/` and uses its own `ls`, `read_file`, `grep`,
`glob`, `write_file`, `edit_file`. Nothing is written to disk. `MemhubBackend` is in
`examples/maintenance/deepagents_backend.py`, built only on public `memhub_lite` names.

## Examples (`examples/maintenance/`)

| # | File | Shows |
| --- | --- | --- |
| 1 | `memory.py` | `Memory` from an Entra-authenticated pool and Azure OpenAI; a deepagents agent on it |
| 2 | `app.py` | `add` / `add(infer=True)` / `search` called directly |
| 3, 4 | `deepagents_backend.py` | replaces the middleware and tools examples (dropped in F7, AD-030): the agent's file tools over pages |
| 5 | `backfill_mlflow.py` | past MLflow sessions through `add(infer=True)`; a second run writes nothing |
| - | `review.py` | `queue` -> `approve(fields=)` -> `reject` |

## Tests

Tests need Postgres with pgvector: set `MEMHUB_TEST_DSN`, or have Docker running. `tests/e2e/` holds the PRD's three
Simulation scenarios and the deepagents scenarios S1-S20 (simulated models). A real-model smoke run on Azure is
opt-in: `MEMHUB_AZURE_SMOKE=1` with the Azure env (see `tests/smoke/test_azure_smoke.py`).

Dream (curator): `mem.dream(workspace_id)` tidies a workspace when it is due, from cron, the app or by hand.

```python
mem.dream_due("plant-a")                          # DreamDue(due=False, reason="quiet: last write 3m ago")
mem.dream("plant-a", tools=agent_tools)           # triage reports, expire `ttl:`, merge, flag contradictions,
                                                  # promote what 3 people noted, suggest; all waits in queue()
m.report("seal is SK-22 now", memory_id=mid, suggestion="seal: Flowserve SK-22")   # an agent flags, the dream fixes
```

A type's `ttl: 7d` lets an old one-off note go: an unreviewed personal note with no machine is archived, anything else
gets a "still true?" flag. Settings under `dream:` (`every`, `min_new`, `quiet`, `max_pending`, `promote_k`,
`suggest_min`, `tool_calls`, `tool_budget`, `lease`). See `examples/maintenance/dream.py`.


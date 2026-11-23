# memhub-lite

Reviewed, typed, versioned memory on your app's own Postgres connection and LangChain models.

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

Every write is reconciled: a duplicate on the same machines merges its evidence, a keyed slot is updated (or
raises a `CONFLICT` when a person set it), and memories on different machines never merge. See
`examples/maintenance/app.py`.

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

See `examples/maintenance/review.py` and `examples/maintenance/backfill_mlflow.py` (past MLflow sessions).

Pages (for a file-based agent such as deepagents): memory read as files, rebuilt from the database on every read.

```python
page = m.render("machine/P-101.md")              # README.md, general.md or <isolate entity type>/<id>.md
page.text                                         # sections per memory.md type, `· also P-102`, `## From model CR-32`
m.render("README.md", personal=True)              # the caller's own memories; the team folder is the default
```

A line an agent writes is checked against what the user said with `memhub_lite.extract.check_line(llm, project,
line, messages, scope=, subjects=)`: one model call, at most one memory, kept only with a quote from a user message.
Subject ids are normalised everywhere: `p 205`, `p_205` and `P-205` are one machine.

`db` is a `psycopg.Connection` or any pool with `.connection()`; memhub never closes it. Settings come
from defaults < `memhub.yaml` < `MEMHUB_*` env < `Memory(config={...})`.

Tests need Postgres with pgvector: set `MEMHUB_TEST_DSN`, or have Docker running.

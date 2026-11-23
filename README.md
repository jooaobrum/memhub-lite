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

`db` is a `psycopg.Connection` or any pool with `.connection()`; memhub never closes it. Settings come
from defaults < `memhub.yaml` < `MEMHUB_*` env < `Memory(config={...})`.

Tests need Postgres with pgvector: set `MEMHUB_TEST_DSN`, or have Docker running.

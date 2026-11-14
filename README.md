# memhub-lite

Reviewed, typed, versioned memory on your app's own Postgres connection and LangChain models.

```python
from memhub_lite import Memory

mem = Memory(db=pool, llm=chat_model, embedder=embeddings)   # creates its tables IF NOT EXISTS
m = mem.scope(workspace_id="plant-a", user_id="tech-42", run_id="ticket-881")
res = m.add("Pump P-101 runs at 7 mm/s")                      # WriteResult(events=[...], dropped=[])
m.get(res.events[0].id)
m.history(res.events[0].id)
```

`db` is a `psycopg.Connection` or any pool with `.connection()`; memhub never closes it. Settings come
from defaults < `memhub.yaml` < `MEMHUB_*` env < `Memory(config={...})`.

Tests need Postgres with pgvector: set `MEMHUB_TEST_DSN`, or have Docker running.

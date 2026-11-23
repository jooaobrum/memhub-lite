"""R1: the refactor of `memory.py` keeps every public signature of `Memory` and `ScopedMemory` (each `Memory` call
still lists `workspace_id`, `user_id`, `run_id`, `agent_id` and `roles`, as the user asked)."""
from __future__ import annotations

import inspect

from memhub_lite import Memory, ScopedMemory

IDS = ["workspace_id", "user_id", "run_id", "agent_id", "roles"]
CALLS = ["add", "update", "propose", "queue", "approve", "reject", "promote", "delete", "delete_all", "get",
         "history", "search", "get_all", "render", "write_page"]


def params(cls, name):
    return list(inspect.signature(getattr(cls, name)).parameters.values())[1:]


def test_memory_calls_list_the_ids():
    for name in CALLS:
        names = [p.name for p in params(Memory, name)]
        assert names[-5:] == IDS, name
        assert all(p.kind is p.KEYWORD_ONLY and p.default in (None, ()) for p in params(Memory, name)[-5:]), name


def test_scoped_calls_are_memory_calls_without_the_ids():
    for name in CALLS:
        scoped = [(p.name, p.kind, p.default) for p in params(ScopedMemory, name)]
        memory = [(p.name, p.kind, p.default) for p in params(Memory, name)][:-5]
        assert scoped == memory, name

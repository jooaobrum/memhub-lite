"""`MemoryIndexMiddleware`: the memory index always in front of the agent.

On every model call it renders the team and personal `README.md` (the list of pages with counts and dates) and appends
it to the system prompt, so the agent knows which page to `read_file` before answering. With `search_top_k > 0` it
also adds the top hits of a search on the last user message (recall without a tool call). Built on public
`memhub_lite` names only; a memory outage never breaks the agent (the index says it is unavailable).

    agent = create_deep_agent(model=..., backend=CompositeBackend(default=StateBackend(),
                              routes={"/memories/": MemhubBackend(memory, workspace_from=..., user_from=...)}),
                              middleware=[MemoryIndexMiddleware(memory, workspace_from=..., user_from=...)])
"""
from __future__ import annotations

from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage

from memhub_lite import Memory

START, END = "<memory_index>", "</memory_index>"


def _value(resolver: Any, context: Any) -> str:
    return str(resolver(context) if callable(resolver) else resolver)


def _pages(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith("- ")]


class MemoryIndexMiddleware(AgentMiddleware):
    def __init__(self, memory: Memory, *, workspace_from: Any, user_from: Any, root: str = "/memories",
                 search_top_k: int = 0, roles: list[str] | None = None) -> None:
        super().__init__()
        self.memory, self.workspace_from, self.user_from = memory, workspace_from, user_from
        self.root, self.search_top_k, self.roles = root.rstrip("/"), search_top_k, roles or []
        self.renders = 0

    def index(self, workspace_id: str, user_id: str, query: str | None = None) -> str:
        ids = {"workspace_id": workspace_id, "user_id": user_id, "run_id": "memory-index", "roles": self.roles}
        try:
            team = _pages(self.memory.render("README.md", **ids).text)
            mine = _pages(self.memory.render("README.md", personal=True, **ids).text)
            hits = (self.memory.search(query, top_k=self.search_top_k, **ids)
                    if query and self.search_top_k else [])
        except Exception as exc:  # noqa: BLE001 - memory down: the agent still answers
            return f"{START}\nmemory unavailable ({type(exc).__name__})\n{END}"
        self.renders += 1
        out = [START, f"Team memory {self.root}/team/{workspace_id}/:", *(team or ["(no pages yet)"]),
               f"Your memory {self.root}/user/{user_id}/:", *(mine or ["(no pages yet)"])]
        if hits:
            out += ["Relevant memories:", *(f"- [{h.type}] {h.content}" for h in hits)]
        out += [("machine/<ID>.md and model/<ID>.md hold what is known about one machine or model; general.md holds "
                 "plant-wide knowledge (fault codes, safety rules). Read the pages a question touches with read_file "
                 "before answering. Save what the user tells you as a line on the page it is about."), END]
        return "\n".join(out)

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        ctx = request.runtime.context if request.runtime is not None else None
        last = next((m.content for m in reversed(request.messages) if isinstance(m, HumanMessage)), None)
        text = self.index(_value(self.workspace_from, ctx), _value(self.user_from, ctx),
                          last if isinstance(last, str) else None)
        base = request.system_prompt or ""
        return handler(request.override(system_prompt=f"{base}\n\n{text}" if base else text))

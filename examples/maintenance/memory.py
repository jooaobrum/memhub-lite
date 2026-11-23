"""Example 1: memhub-lite for the maintenance pilot on Azure (issue #9).

    python examples/maintenance/memory.py     # needs the env below and `pip install azure-identity langchain-openai
                                               # psycopg-pool memhub-lite[deepagents]`

Postgres is Azure Database for PostgreSQL (13+, UTF-8) with Microsoft Entra authentication: no password is stored,
each new connection asks Entra for a token. The chat and embedding models are the app's own Azure OpenAI
deployments, authenticated the same way. memhub-lite builds no model and opens no connection of its own.

    PGHOST=myserver.postgres.database.azure.com  PGDATABASE=maintenance  PGUSER=<Entra user or managed identity>
    AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com/  OPENAI_API_VERSION=2024-10-21
    CHAT_DEPLOYMENT=gpt-4o  EMBEDDING_DEPLOYMENT=text-embedding-3-small  (1536 dimensions)

`entra_connection(credential)` and `build_memory(pool, llm, embedder)` are the parts to copy; `build_agent` puts a
deepagents agent's `/memories/` on the same `Memory` (`user/<id>/` and `team/<plant>/`).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import psycopg

HERE = Path(__file__).parent
PG_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"  # Entra token audience of Azure Postgres
OPENAI_SCOPE = "https://cognitiveservices.azure.com/.default"


def entra_connection(credential: Any) -> type[psycopg.Connection]:
    """A `psycopg.Connection` class whose every new connection uses a fresh Entra token as its password, for
    `ConnectionPool(..., connection_class=entra_connection(DefaultAzureCredential()))`. Tokens expire within the
    hour; a pool keeps connections open longer, which Postgres allows (the token is checked only at login)."""

    class EntraConnection(psycopg.Connection):
        @classmethod
        def connect(cls, conninfo: str = "", **kwargs: Any) -> EntraConnection:
            kwargs["password"] = credential.get_token(PG_SCOPE).token
            return super().connect(conninfo, **kwargs)

    return EntraConnection


def build_memory(pool: Any, llm: Any, embedder: Any, **config: Any) -> Any:
    """`Memory` on the pilot's memory.md: the app's pool and its own Azure OpenAI models, passed in."""
    from memhub_lite import Memory

    return Memory(db=pool, llm=llm, embedder=embedder, config={"memory": str(HERE / "memory.md"), **config})


def build_agent(memory: Any, model: Any, **backend: Any) -> Any:
    """A deepagents agent whose `/memories/` is memhub-lite: `context={"plant": ..., "user": ...}` on each invoke."""
    import importlib.util

    from deepagents import create_deep_agent
    from deepagents.backends import CompositeBackend, StateBackend

    spec = importlib.util.spec_from_file_location("maintenance_deepagents_backend", HERE / "deepagents_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    routes = {"/memories/": module.MemhubBackend(memory, workspace_from=lambda ctx: ctx["plant"],
                                                 user_from=lambda ctx: ctx["user"], **backend)}
    return create_deep_agent(model=model, backend=CompositeBackend(default=StateBackend(), routes=routes))


def azure_models(credential: Any) -> tuple[Any, Any]:  # pragma: no cover - needs Azure OpenAI
    from azure.identity import get_bearer_token_provider
    from langchain_openai import AzureChatOpenAI, AzureOpenAIEmbeddings

    token = get_bearer_token_provider(credential, OPENAI_SCOPE)
    # a reasoning deployment (gpt-5.x / gpt-6.x, e.g. gpt-5.6-luna) refuses `temperature` and, for the agent's tool
    # calls, needs the Responses API: CHAT_REASONING=1 (memhub reroutes its own calls by itself)
    reasoning = os.environ.get("CHAT_REASONING") == "1"
    llm = AzureChatOpenAI(azure_deployment=os.environ["CHAT_DEPLOYMENT"], azure_ad_token_provider=token,
                          **({"use_responses_api": True} if reasoning else {"temperature": 0}))
    embedder = AzureOpenAIEmbeddings(azure_deployment=os.environ["EMBEDDING_DEPLOYMENT"], azure_ad_token_provider=token)
    return llm, embedder


def main() -> None:  # pragma: no cover - needs Azure
    from azure.identity import DefaultAzureCredential
    from psycopg_pool import ConnectionPool

    credential = DefaultAzureCredential()
    pool = ConnectionPool(f"host={os.environ['PGHOST']} dbname={os.environ['PGDATABASE']} user={os.environ['PGUSER']} "
                          "sslmode=require", connection_class=entra_connection(credential), open=True)
    llm, embedder = azure_models(credential)
    memory = build_memory(pool, llm, embedder)
    agent = build_agent(memory, llm)
    out = agent.invoke({"messages": [{"role": "user", "content": "What do we know about P-101?"}]},
                       {"configurable": {"thread_id": "pilot-1"}}, context={"plant": "plant-7", "user": "anna"})
    print(out["messages"][-1].content)


if __name__ == "__main__":
    main()

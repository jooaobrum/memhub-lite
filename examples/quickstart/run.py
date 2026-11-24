"""Plug-and-play first run of memhub-lite.  From the repo root:

    cp examples/quickstart/.env.example examples/quickstart/.env      # then put your OPENAI_API_KEY in it
    docker compose -f examples/quickstart/docker-compose.yml up -d
    uv run python examples/quickstart/run.py

Edit memory.md (what to remember) and memhub.yaml (settings); this file is the part to copy into your app.
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from memhub_lite import Memory

HERE = Path(__file__).parent


def load_env(path: Path) -> None:
    for line in path.read_text().splitlines() if path.exists() else []:
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def main() -> None:
    load_env(HERE / ".env")
    db = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)           # you own the connection
    mem = Memory(
        db=db,
        llm=ChatOpenAI(model="gpt-4.1-mini"),                                  # you own the models
        embedder=OpenAIEmbeddings(model="text-embedding-3-small"),             # 1536 dims = embedding_dim
        config=HERE / "memhub.yaml",                                           # settings; memory.md is found from it
    )
    m = mem.scope(workspace_id="demo", user_id="ana", run_id="first-run")

    print(m.add("Ana's staging database listens on port 5433"))                # stored as written
    chat = [
        {"role": "user", "content": "Hi! I'm Ana, I lead the billing team. We only deploy on Fridays."},
        {"role": "assistant", "content": "Nice to meet you, Ana."},
        {"role": "user", "content": "Please always answer me in short bullet points."},
    ]
    print(m.add(chat, infer=True, thread_id="chat-1"))                         # the model decides what to keep

    for hit in m.search("when do they deploy?"):
        print(f"{hit.similarity:.2f}  {hit.content}")
    print([r.content for r in m.get_all()])                                    # everything stored for this scope


if __name__ == "__main__":
    main()

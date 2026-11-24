"""The app-side models memhub is handed, wrapped to cache answers on disk and count calls and tokens per stage.

memhub only calls `llm.with_structured_output(Schema).invoke(messages)` and `embedder.embed_query(text)`. The
structured call always uses `method="function_calling"`: memhub's `Extraction` has an open `fields` dict, which
OpenAI's strict `json_schema` mode refuses (HTTP 400), so the default would turn every extraction into `bad_output`.

The cache key is (model, schema, messages, salt). A run with a new `salt` resamples every model call; the same salt
replays them, so a second `qa` over the same store costs nothing.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel

CACHE = Path(__file__).resolve().parents[1] / ".cache" / "models.sqlite"


class Cache:
    def __init__(self, path: Path = CACHE):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        self.lock = threading.Lock()

    def get(self, key: str) -> Any:
        with self.lock:
            row = self.db.execute("SELECT v FROM kv WHERE k = ?", (key,)).fetchone()
        return None if row is None else json.loads(row[0])

    def put(self, key: str, value: Any) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", (key, json.dumps(value)))


class Usage:
    """Calls, cache hits and tokens per stage (extract, reconcile, answer, grade, embed)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.data: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    def add(self, stage: str, **counts: int) -> None:
        with self.lock:
            for k, v in counts.items():
                self.data[stage][k] += v

    def snapshot(self) -> dict[str, dict[str, int]]:
        with self.lock:
            return {s: dict(c) for s, c in self.data.items()}


def _key(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, default=str, sort_keys=True).encode()).hexdigest()


def _name(model: Any) -> str:
    return str(getattr(model, "model_name", None) or getattr(model, "model", None) or type(model).__name__)


class CachedChat:
    """A chat model as memhub (structured) and the harness (plain text) call it."""

    def __init__(self, llm: Any, cache: Cache, usage: Usage, stage: str, salt: str = ""):
        self.llm, self.cache, self.usage, self.stage, self.salt = llm, cache, usage, stage, salt

    def with_structured_output(self, schema: type[BaseModel], **_: Any) -> _Structured:
        return _Structured(self, schema)

    def invoke(self, messages: Any) -> str:
        key = _key(_name(self.llm), None, messages, self.salt)
        if (hit := self.cache.get(key)) is not None:
            self.usage.add(self.stage, calls=1, cached=1)
            return hit
        msg = self.llm.invoke(messages)
        self._count(msg)
        self.cache.put(key, msg.content)
        return msg.content

    def _count(self, msg: Any) -> None:
        meta = getattr(msg, "usage_metadata", None) or {}
        self.usage.add(self.stage, calls=1, input_tokens=meta.get("input_tokens", 0),
                       output_tokens=meta.get("output_tokens", 0))


class _Structured:
    def __init__(self, chat: CachedChat, schema: type[BaseModel]):
        self.chat, self.schema = chat, schema

    def invoke(self, messages: Any) -> BaseModel:
        c = self.chat
        key = _key(_name(c.llm), self.schema.model_json_schema(), messages, c.salt)
        if (hit := c.cache.get(key)) is not None:
            c.usage.add(c.stage, calls=1, cached=1)
            return self.schema.model_validate(hit)
        out = c.llm.with_structured_output(self.schema, method="function_calling", include_raw=True).invoke(messages)
        c._count(out["raw"])
        if out.get("parsing_error") or out.get("parsed") is None:
            c.usage.add(c.stage, unreadable=1)
            raise ValueError(f"unreadable structured answer: {out.get('parsing_error')}")  # memhub samples again
        parsed = out["parsed"]
        parsed = parsed if isinstance(parsed, self.schema) else self.schema.model_validate(parsed)
        c.cache.put(key, parsed.model_dump(mode="json"))
        return parsed


class CachedEmbeddings:
    def __init__(self, embedder: Any, cache: Cache, usage: Usage):
        self.embedder, self.cache, self.usage = embedder, cache, usage

    def embed_query(self, text: str) -> list[float]:
        key = _key("embed", _name(self.embedder), text)
        if (hit := self.cache.get(key)) is not None:
            self.usage.add("embed", calls=1, cached=1)
            return hit
        vec = list(self.embedder.embed_query(text))
        self.usage.add("embed", calls=1)
        self.cache.put(key, vec)
        return vec

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]


def openai(chat: str, embed: str) -> tuple[Any, Any]:
    """The default models (OPENAI_API_KEY from the env or the repo's `.env`)."""
    from langchain_openai import ChatOpenAI, OpenAIEmbeddings

    fixed = {} if chat.startswith(("gpt-5", "gpt-6", "o")) else {"temperature": 0}  # these reject `temperature`
    return ChatOpenAI(model=chat, max_retries=6, timeout=90, **fixed), OpenAIEmbeddings(model=embed, max_retries=6, timeout=90)

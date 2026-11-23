"""Deterministic, network-free fakes (ported from full memhub's tests/fakes.py, cut to what F1 needs).

- `FakeEmbeddings`: hash-based bag-of-words vectors; identical text embeds identically. No network.
- `FakeChatModel`: a LangChain-like chat model that only offers `with_structured_output`; counts calls.
- `DuckPool`: a pool with `.connection()` and `.close()`, built on plain psycopg so no test imports
  `psycopg_pool`. `checkouts` counts every connection handed out: zero checkouts means zero SQL.
"""
from __future__ import annotations

import hashlib
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg import pq


class FakeEmbeddings:
    """`pinned` maps a text to the vector it embeds to, so a test can set a similarity exactly (see `at`)."""

    def __init__(self, dims: int = 16):
        self.dims = dims
        self.calls = 0
        self.pinned: dict[str, list[float]] = {}

    def embed_query(self, text: str) -> list[float]:
        self.calls += 1
        return self.pinned.get(text) or self._vec(text)

    def at(self, similarity: float) -> list[float]:
        """A unit vector whose cosine similarity to `axis()` is `similarity`."""
        vec = [0.0] * self.dims
        vec[0], vec[1] = similarity, math.sqrt(max(0.0, 1 - similarity * similarity))
        return vec

    def axis(self) -> list[float]:
        return self.at(1.0)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += len(texts)
        return [self._vec(t) for t in texts]

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        for word in text.lower().split():
            digest = int(hashlib.sha256(word.encode()).hexdigest(), 16)
            vec[digest % self.dims] += 1.0 if (digest // self.dims) % 2 == 0 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class FakeChatModel:
    def __init__(self, queue: list[Any] | None = None):
        self.queue = list(queue or [])
        self.calls = 0
        self.invokes = 0  # model calls only (`calls` also counts with_structured_output)
        self.prompts: list[Any] = []

    def with_structured_output(self, schema: Any, **_kwargs: Any) -> FakeChatModel:
        self.calls += 1
        return self

    def invoke(self, *args: Any, **_kwargs: Any) -> Any:
        self.calls += 1
        self.invokes += 1
        self.prompts.append(args[0] if args else None)
        if not self.queue:
            raise AssertionError("FakeChatModel queue exhausted")
        out = self.queue.pop(0)
        if isinstance(out, BaseException):
            raise out
        return out


class DuckPool:
    """What psycopg_pool.ConnectionPool offers memhub: `connection()` as a context manager, and `close()`."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self.closed = False
        self.checkouts = 0
        self._idle: list[psycopg.Connection] = []

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        if self.closed:
            raise RuntimeError("pool is closed")
        self.checkouts += 1
        conn = self._idle.pop() if self._idle else psycopg.connect(self.dsn)
        try:
            yield conn
            if conn.info.transaction_status != pq.TransactionStatus.IDLE:
                conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            self._idle.append(conn)

    def close(self) -> None:
        for conn in self._idle:
            conn.close()
        self._idle.clear()
        self.closed = True

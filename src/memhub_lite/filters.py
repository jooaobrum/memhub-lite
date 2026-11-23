"""The `filters=` grammar of `search` and `get_all` (F3 door 3), checked against memory.md and turned into SQL.

    {"entities": {"type": "machine", "id": {"prefix": "PRD_"}}}
    {"OR": [{"types": ["fix"]}, {"areas": "pumps"}], "observed_at": {"gte": "2026-10-01"}}

Top-level keys are ANDed. A bad filter raises `ValidationError` before any database or model call. Every node turns
into one boolean SQL expression that is never null, so `NOT` of a node is its plain negation.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from memhub_lite.errors import ValidationError
from memhub_lite.schema import subject_id

FIELDS = ("entities", "entity_type", "types", "areas", "observed_at", "content")
COMBINATORS = ("AND", "OR", "NOT")
_ALLOWED = ", ".join(FIELDS + COMBINATORS)
_ID_OPS = ("in", "prefix", "contains")


class Node:
    """A node of the filter tree: `sql(params)` appends its values to `params` and returns `%s` placeholders."""

    def sql(self, params: list[Any]) -> str:  # pragma: no cover - every node overrides it
        raise NotImplementedError


@dataclass(frozen=True)
class EntityIs(Node):
    type: str
    op: str  # in | prefix | contains
    values: tuple[str, ...]

    def sql(self, params: list[Any]) -> str:
        if self.op == "in":
            params.extend(Jsonb([{"type": self.type, "id": v}]) for v in self.values)
            return "(" + " OR ".join("entities @> %s" for _ in self.values) + ")"
        params.extend([self.type, self.values[0]])
        test = "starts_with(e->>'id', %s)" if self.op == "prefix" else "strpos(e->>'id', %s) > 0"
        return f"EXISTS (SELECT 1 FROM jsonb_array_elements(entities) e WHERE e->>'type' = %s AND {test})"


@dataclass(frozen=True)
class EntityTypeIn(Node):
    types: tuple[str, ...]

    def sql(self, params: list[Any]) -> str:
        params.extend(Jsonb([{"type": t}]) for t in self.types)
        return "(" + " OR ".join("entities @> %s" for _ in self.types) + ")"


@dataclass(frozen=True)
class TypeIn(Node):
    types: tuple[str, ...]

    def sql(self, params: list[Any]) -> str:
        params.append(list(self.types))
        return "type = ANY(%s)"


@dataclass(frozen=True)
class AreaIn(Node):
    areas: tuple[str, ...]

    def sql(self, params: list[Any]) -> str:
        params.append(list(self.areas))
        return "areas && %s::text[]"


@dataclass(frozen=True)
class TimeRange(Node):
    gte: datetime | None = None
    lt: datetime | None = None
    lte: datetime | None = None

    def sql(self, params: list[Any]) -> str:
        parts = []
        for op, value in ((">=", self.gte), ("<", self.lt), ("<=", self.lte)):
            if value is not None:
                params.append(value)
                parts.append(f"observed_at {op} %s")
        return "(" + " AND ".join(parts) + ")"


@dataclass(frozen=True)
class ContentContains(Node):
    text: str

    def sql(self, params: list[Any]) -> str:
        params.append(self.text)
        return "strpos(lower(content), lower(%s)) > 0"


@dataclass(frozen=True)
class AllOf(Node):
    parts: tuple[Node, ...]

    def sql(self, params: list[Any]) -> str:
        return "(" + " AND ".join(p.sql(params) for p in self.parts) + ")"


@dataclass(frozen=True)
class AnyOf(Node):
    parts: tuple[Node, ...]

    def sql(self, params: list[Any]) -> str:
        return "(" + " OR ".join(p.sql(params) for p in self.parts) + ")"


@dataclass(frozen=True)
class NotOf(Node):
    part: Node

    def sql(self, params: list[Any]) -> str:
        return f"NOT {self.part.sql(params)}"


def all_of(*parts: Node | None) -> Node | None:
    kept = tuple(p for p in parts if p is not None)
    return None if not kept else kept[0] if len(kept) == 1 else AllOf(kept)


@dataclass
class Parsed:
    """A checked filter. `items`: the top-level `entities` (what `widen` widens from); `rest`: everything else, types
    included; `tree()`: the whole filter as one node."""

    items: list[EntityIs] = field(default_factory=list)
    rest: Node | None = None
    has_combinator: bool = False

    def tree(self) -> Node | None:
        return all_of(self.items[0] if len(self.items) == 1 else (AnyOf(tuple(self.items)) if self.items else None),
                      self.rest)


@dataclass(frozen=True)
class Declared:
    """What memory.md declares: names a filter may use."""

    types: tuple[str, ...]
    areas: tuple[str, ...]
    entities: tuple[str, ...]
    isolated: tuple[str, ...] = ()  # entity types whose exact ids are normalised like stored ones (AD-032)


def parse(filters: Any, declared: Declared, *, types: Any = None, widen: bool = False) -> Parsed:
    """`filters` (a dict, its JSON text, or None) and the `types=` parameter, checked; `ValidationError` otherwise."""
    if types is not None:
        types = _types(types, declared)
    if isinstance(filters, str):  # a model's tool call may send the object as JSON text
        try:
            filters = json.loads(filters)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"filters is not valid JSON: {exc}") from None
    if filters is None:
        if widen:
            raise ValidationError('widen=True needs filters={"entities": [...]} to widen from')
        return Parsed(rest=TypeIn(types) if types else None)
    if not isinstance(filters, dict):
        raise ValidationError(f"filters must be a dict, not {type(filters).__name__}")
    _keys(filters)
    if "types" in filters and types is not None:
        raise ValidationError("types is given both as a parameter and in filters: keep one")
    out = Parsed(has_combinator=any(k in COMBINATORS for k in filters))
    if "entities" in filters:
        out.items = _entities(filters["entities"], declared)
    out.rest = all_of(TypeIn(types) if types else None,
                      *(_field(k, v, declared) for k, v in filters.items() if k != "entities"))
    if widen and out.has_combinator:
        raise ValidationError("widen=True takes no AND / OR / NOT at the top level of filters: put the other keys "
                              'beside a top-level "entities"')
    if widen and not out.items:
        raise ValidationError('widen=True needs filters={"entities": [...]} to widen from')
    return out


def _keys(node: dict) -> None:
    if unknown := [k for k in node if k not in FIELDS + COMBINATORS]:
        raise ValidationError(f"unknown filter {unknown[0]!r} (allowed: {_ALLOWED})")


def _node(node: Any, declared: Declared) -> Node:
    """A filter inside AND / OR / NOT: a non-empty dict whose keys are ANDed."""
    if not isinstance(node, dict) or not node:
        raise ValidationError(f"a filter inside AND / OR / NOT is a non-empty dict, got {node!r}")
    _keys(node)
    return all_of(*(_field(k, v, declared) for k, v in node.items()))  # type: ignore[return-value]


def _field(key: str, value: Any, declared: Declared) -> Node:
    if key in ("AND", "OR"):
        if not isinstance(value, list) or not value:
            raise ValidationError(f"{key} takes a non-empty list of filters, got {value!r}")
        parts = tuple(_node(v, declared) for v in value)
        return AllOf(parts) if key == "AND" else AnyOf(parts)
    if key == "NOT":
        if not isinstance(value, dict):
            raise ValidationError(f"NOT takes one filter (a dict), got {value!r}")
        return NotOf(_node(value, declared))
    if key == "entities":
        items = _entities(value, declared)
        return items[0] if len(items) == 1 else AnyOf(tuple(items))
    if key == "entity_type":
        return EntityTypeIn(_declared("entity type", _one_or_in(key, value), declared.entities))
    if key == "types":
        return TypeIn(_types(value, declared))
    if key == "areas":
        return AreaIn(_declared("area", _one_or_in(key, value), declared.areas))
    if key == "content":
        if not isinstance(value, dict) or set(value) != {"contains"}:
            raise ValidationError(f'content takes {{"contains": "<text>"}}, got {value!r}')
        return ContentContains(_text(key, "contains", value["contains"]))
    return _time(value)  # observed_at


def _declared(what: str, names: tuple[str, ...], allowed: tuple[str, ...]) -> tuple[str, ...]:
    for n in names:
        if n not in allowed:
            raise ValidationError(f"unknown {what} {n!r} (memory.md declares {', '.join(sorted(allowed)) or 'none'})")
    return names


def _types(value: Any, declared: Declared) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(t, str) and t for t in value):
        raise ValidationError(f"types takes a non-empty list of memory type names, got {value!r}")
    return _declared("memory type", tuple(value), declared.types)


def _text(key: str, op: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValidationError(f"{key} {op} takes a non-empty string, got {value!r}")
    return value


def _one_or_in(key: str, value: Any) -> tuple[str, ...]:
    if isinstance(value, str) and value:
        return (value,)
    if isinstance(value, dict):
        if set(value) != {"in"}:
            bad = next(k for k in value if k != "in") if value else "in"
            raise ValidationError(f'{key} takes a value or {{"in": [...]}}, not the operator {bad!r}')
        if not isinstance(value["in"], list) or not value["in"]:
            raise ValidationError(f"{key} in takes a non-empty list, got {value['in']!r}")
        return tuple(_text(key, "in", v) for v in value["in"])
    raise ValidationError(f'{key} takes a non-empty string or {{"in": [...]}}, got {value!r}')


def _entities(value: Any, declared: Declared) -> list[EntityIs]:
    items = value if isinstance(value, list) else [value]
    if not items:
        raise ValidationError('entities takes at least one {"type", "id"}')
    return [_entity(e, declared) for e in items]


def _entity(e: Any, declared: Declared) -> EntityIs:
    if not isinstance(e, dict) or "type" not in e or "id" not in e or set(e) - {"type", "id"}:
        raise ValidationError(f'an entity filter is {{"type": str, "id": str or {{"in" | "prefix" | "contains": ...}}}}'
                              f", got {e!r} (id is required)")
    _declared("entity type", (e["type"],) if isinstance(e["type"], str) else (repr(e["type"]),), declared.entities)
    id_ = e["id"]
    same = subject_id if e["type"] in declared.isolated else str
    if isinstance(id_, str) and id_:
        return EntityIs(e["type"], "in", (same(id_),))
    if not isinstance(id_, dict) or len(id_) != 1:
        raise ValidationError(f'an entity id is a string or one of {{"in" | "prefix" | "contains": ...}}, got {id_!r}')
    op, arg = next(iter(id_.items()))
    if op not in _ID_OPS:
        raise ValidationError(f"unknown entity id operator {op!r} (allowed: in, prefix, contains)")
    if op == "in":
        if not isinstance(arg, list) or not arg:
            raise ValidationError(f"entity id in takes a non-empty list, got {arg!r}")
        return EntityIs(e["type"], "in", tuple(same(_text("entity id", "in", a)) for a in arg))
    return EntityIs(e["type"], op, (_text("entity id", op, arg),))


def _bound(op: str, value: Any) -> tuple[datetime, bool]:
    """A bound as an aware datetime, and whether it was a bare date (a whole UTC day)."""
    if isinstance(value, str):
        try:
            if len(value) == 10:
                return datetime.combine(date.fromisoformat(value), time(), tzinfo=UTC), True
            parsed = datetime.fromisoformat(value)
        except ValueError:
            pass
        else:
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)), False
    raise ValidationError(f"observed_at {op} takes an ISO 8601 date or datetime, got {value!r}")


def _time(value: Any) -> TimeRange:
    if not isinstance(value, dict) or not value:
        raise ValidationError(f'observed_at takes {{"gte": <date>, "lte": <date>}} (one or both), got {value!r}')
    if bad := [k for k in value if k not in ("gte", "lte")]:
        raise ValidationError(f"unknown operator {bad[0]!r} on observed_at (allowed: gte, lte)")
    gte = lt = lte = None
    if "gte" in value:
        gte, _ = _bound("gte", value["gte"])
    if "lte" in value:
        upper, whole_day = _bound("lte", value["lte"])
        lt, lte = (upper + timedelta(days=1), None) if whole_day else (None, upper)
    return TimeRange(gte=gte, lt=lt, lte=lte)

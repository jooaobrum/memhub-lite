"""Memory types declared in memory.md: one pydantic model per type, built from a template or `fields:`.

    sighting: "Saw {species}[ ({count:int?})]"            # short form: the template declares the fields
    fix:                                                  # long form
      content_template: "{symptom} -> {steps}"
      fields: {symptom: str, steps: "list[{cause: str, action: str}]", outcome: str}
      require: {outcome: solved}
      scopes: [workspace]

A field type is `str`, `int`, `float`, `bool`, `list[str]`, `list[int]` (a trailing `?` makes it optional) or, in
`fields:` only, `list[{a: str, b: int?}]` (`list[{a, b}]` = all `str`). A keyed type has a reserved `key` field whose
value is one of its `keys` (AD-008). `check` is the one field check of every write and of `check_fields`.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from string import Formatter
from typing import Any

import pydantic
from pydantic import BaseModel, ConfigDict, Field, create_model

from memhub_lite.errors import ConfigError, ValidationError

OPTIONS = ("fields", "content_template", "review", "scopes", "keyed", "keys", "area", "require", "ttl")
SCOPES = ("user", "workspace")
_ITEM_SCALARS: dict[str, Any] = {"str": str, "int": int, "float": float, "bool": bool}
_SCALARS: dict[str, Any] = {**_ITEM_SCALARS, "list[str]": list[str], "list[int]": list[int]}
_ALLOWED = "str, int, float, bool, list[str], list[int], list[{name: type, ...}] (a trailing ? = optional)"
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_OBJECTS = re.compile(r"list\[\{(.*)\}\]")
_PLACEHOLDER = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?::([^?]+))?(\?)?")


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: str  # a key of _SCALARS, or "objects"
    optional: bool
    items: tuple[tuple[str, str, bool], ...] = ()  # objects only: (name, scalar, optional) in declared order
    description: str | None = None
    default: Any = None


@dataclass
class TypeSpec:
    name: str
    fields: dict[str, FieldSpec]
    template: str | None  # bare placeholders; None = the content is the `content` field
    model: type[BaseModel]
    review: bool | None = None
    scopes: tuple[str, ...] | None = None
    keyed: bool = False
    keys: dict[str, str] = field(default_factory=dict)
    area: str | None = None
    require: dict[str, Any] = field(default_factory=dict)
    ttl: timedelta | None = None  # F14: past it, a dream archives or flags the memory


# --- building a type from memory.md ------------------------------------------------------------------------------


_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def duration(text: Any, units: str = "mhdw") -> timedelta | None:
    """`7d` -> 7 days (`<n>` >= 1, a unit of `units`); None for anything else."""
    m = re.fullmatch(r"([1-9][0-9]*)([a-z])", text.strip()) if isinstance(text, str) else None
    return timedelta(**{_UNITS[m.group(2)]: int(m.group(1))}) if m and m.group(2) in units else None


def _field_type(type_name: str, name: str, raw: Any) -> FieldSpec:
    info = raw if isinstance(raw, dict) else {"type": raw}
    if isinstance(raw, dict) and (extra := sorted(set(raw) - {"type", "description", "default"})):
        raise ConfigError(f"field {name!r} of type {type_name!r}: unknown key {extra[0]!r} "
                          "(allowed: type, description, default)")
    text = str(info.get("type", "str")).strip()
    optional = text.endswith("?")
    base = text[:-1].strip() if optional else text
    bad = ConfigError(f"field {name!r} of type {type_name!r}: unknown type {text!r} (use {_ALLOWED})")
    if base in _SCALARS:
        spec = FieldSpec(name, base, optional)
    elif m := _OBJECTS.fullmatch(base):
        items: list[tuple[str, str, bool]] = []
        for part in m.group(1).split(","):
            item_name, _, item_type = part.partition(":")
            item_name, item_type = item_name.strip(), (item_type.strip() or "str")
            item_opt = item_type.endswith("?")
            item_base = item_type[:-1].strip() if item_opt else item_type
            if not _NAME.fullmatch(item_name) or item_base not in _ITEM_SCALARS or item_name in {i[0] for i in items}:
                raise bad
            items.append((item_name, item_base, item_opt))
        spec = FieldSpec(name, "objects", optional, tuple(items))
    else:
        raise bad
    return FieldSpec(spec.name, spec.kind, spec.optional, spec.items, info.get("description"), info.get("default"))


def _parse_template(type_name: str, template: str) -> tuple[dict[str, str], str]:
    """The fields a template declares (`{name}`, `{name?}`, `{name:int?}`) and the template with bare placeholders."""
    found: dict[str, str] = {}

    def one(m: re.Match[str]) -> str:
        inner = m.group(1)
        if inner.startswith("{"):  # `{{` is a literal brace
            return m.group(0)
        p = _PLACEHOLDER.fullmatch(inner.strip())
        if p is None:
            raise ConfigError(f"type {type_name!r}: {{{inner}}} is not a field (write {{name}}, {{name?}} or "
                              "{name:int?})")
        name, kind, opt = p.group(1), (p.group(2) or "str").strip(), p.group(3) or ""
        if kind not in _SCALARS:
            raise ConfigError(f"field {name!r} of type {type_name!r}: unknown type {kind!r} (use {_ALLOWED})")
        if found.get(name, kind + opt) != kind + opt:
            raise ConfigError(f"field {name!r} of type {type_name!r} is declared twice with different types")
        found[name] = kind + opt
        return "{" + name + "}"

    _pieces(template, type_name)  # refuse an unbalanced template first
    return found, re.sub(r"\{(\{?[^{}]*)\}", one, template)


def _pieces(template: str, type_name: str = "") -> list[tuple[bool, str]]:
    """`template` cut into `(optional, text)`: text outside `[...]` and each `[...]` section. `[[` / `]]` are literal."""
    out: list[tuple[bool, str]] = []
    buf, section, depth, i = "", False, 0, 0
    while i < len(template):
        ch, two = template[i], template[i:i + 2]
        if depth == 0 and two in ("[[", "]]"):
            buf += ch
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
        elif depth == 0 and ch in "[]":
            if (ch == "[") == section:
                raise ConfigError(f"type {type_name!r}: template {template!r} has an unbalanced '{ch}' "
                                  "(write [[ or ]] for a literal bracket)")
            out.append((section, buf))
            buf, section = "", ch == "["
            i += 1
            continue
        buf += ch
        i += 1
    if section or depth:
        raise ConfigError(f"type {type_name!r}: template {template!r} leaves a {'[' if section else '{'} unclosed")
    out.append((False, buf))
    return [(opt, text) for opt, text in out if text or opt]


def _option(type_name: str, key: str, ok: bool, expected: str) -> None:
    if not ok:
        raise ConfigError(f"{type_name}.{key}: must be {expected}")


def build_type(name: str, raw: Any) -> TypeSpec:
    """One type of memory.md's `types:`, or `ConfigError` naming what is wrong."""
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ConfigError(f"type name {name!r}: use letters, digits and _")
    if isinstance(raw, str):
        raw = {"content_template": raw}
    if not isinstance(raw, dict):
        raise ConfigError(f"type {name!r}: write a template (\"{{field}} ...\") or a mapping of options")
    if unknown := [k for k in raw if k not in OPTIONS]:
        raise ConfigError(f"type {name!r}: unknown option {unknown[0]!r} (allowed: {', '.join(OPTIONS)})")

    template = raw.get("content_template")
    _option(name, "content_template", template is None or isinstance(template, str), "a text template")
    declared = raw.get("fields")
    _option(name, "fields", declared is None or (isinstance(declared, dict) and bool(declared)),
            "a mapping of field: type")
    review = raw.get("review")
    _option(name, "review", review is None or isinstance(review, bool), "true or false")
    scopes = raw.get("scopes")
    _option(name, "scopes", scopes is None or (isinstance(scopes, list) and bool(scopes)
                                               and all(s in SCOPES for s in scopes)), "a non-empty list of user, workspace")
    keyed = raw.get("keyed", False)
    _option(name, "keyed", isinstance(keyed, bool), "true or false")
    area = raw.get("area")
    _option(name, "area", area in (None, "required", "optional"), "required or optional")
    keys = raw.get("keys")
    _option(name, "keys", keys is None or (isinstance(keys, dict) and all(isinstance(k, str) for k in keys)),
            "a mapping of key: description")
    require = raw.get("require") or {}
    _option(name, "require", isinstance(require, dict) and all(
        isinstance(v, (str, int, float, bool)) for v in require.values()), "a mapping of field: value")
    ttl = raw.get("ttl")
    _option(name, "ttl", ttl is None or duration(ttl, "hdw") is not None, "<n>h, <n>d or <n>w (e.g. 7d)")
    if keyed and not keys:
        raise ConfigError(f"type {name!r}: a keyed type must list its `keys`")
    if keys and not keyed:
        raise ConfigError(f"type {name!r}: `keys` needs `keyed: true`")

    fields: dict[str, FieldSpec] = {}
    bare = None
    if declared:
        for fname, ftype in declared.items():
            if not isinstance(fname, str) or not _NAME.fullmatch(fname):
                raise ConfigError(f"type {name!r}: field name {fname!r}: use letters, digits and _")
            fields[fname] = _field_type(name, fname, ftype)
    if template is not None:
        from_template, bare = _parse_template(name, template)
        if declared:
            if missing := [p for p in from_template if p not in fields]:
                raise ConfigError(f"type {name!r}: the template uses {{{missing[0]}}}, which `fields:` does not "
                                  "declare")
        else:
            fields = {n: _field_type(name, n, t) for n, t in from_template.items()}
    elif declared:
        if "content" not in fields:
            raise ConfigError(f"type {name!r}: declares `fields:` with no `content_template` and no `content` "
                              "field; add a content_template")
    else:
        fields = {"content": FieldSpec("content", "str", False)}
    if template is None and (fields["content"].kind != "str" or fields["content"].optional):
        raise ConfigError(f"type {name!r}: the `content` field must be a required str")
    if keyed:
        key = fields.get("key")
        if key is not None and (key.kind != "str" or key.optional):
            raise ConfigError(f"type {name!r}: a keyed type's `key` field must be a required str")
        if key is None:
            fields = {"key": FieldSpec("key", "str", False), **fields}
    if missing := [f for f in require if f not in fields]:
        raise ConfigError(f"type {name!r}: `require` names {missing[0]!r}, which the type does not declare")
    for fname, want in require.items():
        kind = fields[fname].kind
        fits = (kind == "str" and isinstance(want, str)) or (kind == "bool" and isinstance(want, bool)) or (
            kind in ("int", "float") and isinstance(want, (int, float)) and not isinstance(want, bool)
            and (kind == "float" or isinstance(want, int)))
        if not fits:
            raise ConfigError(f"{name}.require.{fname}: {want!r} is not a {kind} value (quote text in the yaml, "
                              f"e.g. \"{want}\")")

    return TypeSpec(name=name, fields=fields, template=bare, model=_model(name, fields), review=review,
                    scopes=tuple(scopes) if scopes else None, keyed=keyed,
                    keys={k: "" if v is None else str(v) for k, v in (keys or {}).items()}, area=area,
                    require=dict(require), ttl=None if ttl is None else duration(ttl, "hdw"))


def _model(type_name: str, fields: dict[str, FieldSpec]) -> type[BaseModel]:
    """Field names go through aliases, so a field may be called `json` or `copy` without shadowing BaseModel."""
    forbid = ConfigDict(extra="forbid")
    spec: dict[str, Any] = {}
    for i, f in enumerate(fields.values()):
        if f.kind == "objects":
            item = create_model(f"{type_name}_{f.name}_item", __config__=forbid, **{
                f"f{j}": (_ITEM_SCALARS[t] | None if opt else _ITEM_SCALARS[t], Field(None if opt else ..., alias=n))
                for j, (n, t, opt) in enumerate(f.items)})
            base: Any = list[item]  # type: ignore[valid-type]
        else:
            base = _SCALARS[f.kind]
        default = f.default if f.default is not None else (None if f.optional else ...)
        spec[f"f{i}"] = (base | None if f.optional else base, Field(default, alias=f.name, description=f.description))
    return create_model(f"{type_name}_fields", __config__=forbid, **spec)


# --- checking and rendering fields ---------------------------------------------------------------------------------


def _blank(value: Any) -> bool:
    return (isinstance(value, str) and not value.strip()) or (isinstance(value, list) and not value)


def check(spec: TypeSpec, fields: Any) -> dict[str, Any]:
    """`{"content", "payload"}` for `fields` as a `spec` memory, or `ValidationError` naming what is wrong."""
    if not isinstance(fields, dict):
        raise ValidationError(f"{spec.name}: fields must be a mapping, not {fields.__class__.__name__}")
    data = dict(fields)
    if spec.keyed:
        allowed = ", ".join(spec.keys)
        given = data.get("key")
        if given is None:
            raise ValidationError(f"{spec.name}: key is required, one of: {allowed}", "unknown_key")
        match = next((k for k in spec.keys if isinstance(given, str) and k.casefold() == given.strip().casefold()), None)
        if match is None:
            raise ValidationError(f"{spec.name}: key {given!r} is not allowed (allowed keys: {allowed})",
                                  "unknown_key")
        data["key"] = match
    try:
        payload = spec.model.model_validate(data).model_dump(by_alias=True, exclude_none=True)
    except pydantic.ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or spec.name}: {e['msg']}" for e in exc.errors())
        raise ValidationError(f"{spec.name}: {problems}") from None
    for f in spec.fields.values():
        value = payload.get(f.name)
        if not f.optional and _blank(value):
            raise ValidationError(f"{spec.name}: {f.name}: must not be empty")
        if f.kind == "objects":
            for i, item in enumerate(value or []):
                for n, _, opt in f.items:
                    if not opt and _blank(item.get(n)):
                        raise ValidationError(f"{spec.name}: {f.name}.{i}.{n}: must not be empty")
    for name, want in spec.require.items():
        got = payload.get(name)
        same = (got.strip().casefold() == want.strip().casefold() if isinstance(got, str) and isinstance(want, str)
                else got == want and isinstance(got, bool) == isinstance(want, bool))
        if not same:
            raise ValidationError(f"{spec.name}: {name} must be {want!r} (got {'nothing' if got is None else repr(got)})",
                                  "require")
    content = payload["content"] if spec.template is None else render(spec, payload)
    if not content.strip():
        raise ValidationError(f"{spec.name}: the content is empty")
    return {"content": content, "payload": payload}


def _text(f: FieldSpec, value: Any) -> str:
    if value is None:
        return ""
    if f.kind == "objects":
        return "; ".join(" -> ".join(str(item[n]) for n, _, _ in f.items if item.get(n) not in (None, ""))
                         for item in value)
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def render(spec: TypeSpec, payload: dict[str, Any]) -> str:
    """The content from the template (door 3): a `[...]` section is left out when one of its fields is empty."""
    assert spec.template is not None
    texts = defaultdict(str, {n: _text(f, payload.get(n)) for n, f in spec.fields.items()})
    out = []
    for optional, text in _pieces(spec.template, spec.name):
        if optional and any(n and not texts[n] for _, n, _, _ in Formatter().parse(text)):
            continue
        out.append(text.format_map(texts))
    return "".join(out)


_SUBJECT_SEP = re.compile(r"[\s_]")


def subject_id(value: str) -> str:
    """AD-032: a subject id as stored and shown: trimmed, upper case, each space and `_` -> `-` (`p 205` -> `P-205`)."""
    return _SUBJECT_SEP.sub("-", value.strip()).upper()


def subjects(entities: list[dict[str, Any]], isolated: Any) -> list[dict[str, Any]]:
    """`entities` with the id of each entity of an `isolate` type normalised; a tag id stays as given."""
    return [dict(e, id=subject_id(e["id"])) if e["type"] in isolated else dict(e) for e in entities]

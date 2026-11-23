"""Settings: defaults < memhub.yaml < `MEMHUB_*` env < `Memory(config={...})`.

memhub.yaml holds memory behaviour only: no key can carry a connection or a secret, and an unknown key is
refused naming its layer. Env names are `MEMHUB_` plus the key path in upper case joined by `__`; each value is
parsed as a YAML scalar. An env name that is not a setting is ignored (the prefix is shared with test and app env).
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

import pydantic
import yaml
from pydantic import BaseModel, ConfigDict, Field

from memhub_lite.errors import ConfigError
from memhub_lite.schema import TypeSpec, build_type

PREFIX_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"
DEFAULT_FILE = "memhub.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Roles(_Strict):
    approve: str = "approver"


class Reconcile(_Strict):
    duplicate: float = 0.92
    judge_band: tuple[float, float] = (0.80, 0.92)


class Search(_Strict):
    min_similarity: float = 0.3
    hybrid: bool = True
    stopwords: list[str] = Field(default_factory=list)


class Extraction(_Strict):
    segment_max_user_turns: int = Field(10, ge=1, strict=True)


class Ingestion(_Strict):
    remember_context: int = Field(30, ge=0, strict=True)  # messages a page line is read with (F10)


Duration = Annotated[str, Field(pattern=r"^[1-9][0-9]*[mhdw]$")]  # 15m, 24h, 7d, 2w


class Dream(_Strict):  # F14
    every: Duration = "24h"
    min_new: int = Field(20, ge=0, strict=True)
    quiet: Duration = "15m"
    max_pending: int = Field(30, ge=1, strict=True)
    promote_k: int = Field(3, ge=2, strict=True)
    suggest_min: int = Field(5, ge=2, strict=True)
    tool_calls: int = Field(3, ge=0, strict=True)
    tool_budget: int = Field(50, ge=0, strict=True)
    lease: Duration = "1h"


class Settings(_Strict):
    memory: str = "./memory.md"
    table_prefix: str = Field("memhub", pattern=PREFIX_PATTERN)
    embedding_dim: int = Field(1536, gt=0)
    review: Literal["none", "workspace", "all"] = "workspace"
    roles: Roles = Field(default_factory=Roles)
    reconcile: Reconcile = Field(default_factory=Reconcile)
    search: Search = Field(default_factory=Search)
    extraction: Extraction = Field(default_factory=Extraction)
    ingestion: Ingestion = Field(default_factory=Ingestion)
    dream: Dream = Field(default_factory=Dream)


def _field_model(model: type[BaseModel], name: str) -> type[BaseModel] | None:
    """The nested settings model behind `name`, or None for a leaf."""
    ann = model.model_fields[name].annotation
    return ann if isinstance(ann, type) and issubclass(ann, BaseModel) else None


def _unknown(model: type[BaseModel], data: Mapping[str, Any], path: tuple[str, ...] = ()) -> list[str]:
    out = []
    for key, value in data.items():
        if key not in model.model_fields:
            out.append(".".join((*path, str(key))))
        elif (sub := _field_model(model, key)) is not None and isinstance(value, Mapping):
            out.extend(_unknown(sub, value, (*path, key)))
    return out


def _env_layer(environ: Mapping[str, str]) -> dict[str, Any]:
    layer: dict[str, Any] = {}
    for name, raw in environ.items():
        if not name.startswith("MEMHUB_"):
            continue
        path = name[len("MEMHUB_"):].lower().split("__")
        model: type[BaseModel] | None = Settings
        for part in path[:-1]:
            model = _field_model(model, part) if model and part in model.model_fields else None
        if model is None or path[-1] not in model.model_fields or _field_model(model, path[-1]) is not None:
            continue  # not a setting: ignored
        is_str = model.model_fields[path[-1]].annotation is str
        try:
            value = raw if is_str else yaml.safe_load(raw)
        except yaml.YAMLError:
            value = raw
        node = layer
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value
    return layer


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must hold a mapping of settings")
    return data


def _merge(base: dict[str, Any], top: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in top.items():
        out[k] = _merge(out[k], v) if isinstance(v, Mapping) and isinstance(out.get(k), dict) else v
    return out


def _has(data: Mapping[str, Any], loc: tuple[Any, ...]) -> bool:
    node: Any = data
    for part in loc:
        if not isinstance(node, Mapping) or part not in node:
            return False
        node = node[part]
    return True


def _get(data: Mapping[str, Any], loc: tuple[Any, ...]) -> Any:
    node: Any = data
    for part in loc:
        node = node[part]
    return node


def resolve(config: str | Path | Mapping[str, Any] | None = None,
            environ: Mapping[str, str] | None = None) -> Settings:
    """The settings for one `Memory`: `config` is a path, a dict (the code layer, AD-003) or None."""
    return _validate(_layers(config, environ))


def load(config: str | Path | Mapping[str, Any] | None = None,
         environ: Mapping[str, str] | None = None) -> tuple[Settings, Project]:
    """The settings and the project's memory.md. A relative `memory:` resolves against the memhub.yaml that set it,
    else the working directory; memory.md's `review` sits just above memhub.yaml, which may not set it too."""
    layers = _layers(config, environ)
    yaml_name, yaml_layer = layers[0]
    setter = next(((n, layer) for n, layer in reversed(layers) if "memory" in layer), None)
    where = Path(str(setter[1]["memory"] if setter else Settings.model_fields["memory"].default)).expanduser()
    if not where.is_absolute():
        where = (Path(yaml_name).resolve().parent if setter and setter[0] == yaml_name else Path.cwd()) / where
    project = read_project(where)
    if project.review is not None:
        if "review" in yaml_layer:
            raise ConfigError(f"review is set in both {yaml_name} and {where}: keep one")
        layers.insert(1, (str(where), {"review": project.review}))
    return _validate(layers), project


def _layers(config: str | Path | Mapping[str, Any] | None,
            environ: Mapping[str, str] | None) -> list[tuple[str, dict[str, Any]]]:
    environ = os.environ if environ is None else environ
    code: dict[str, Any] = {}
    if isinstance(config, Mapping):
        code = dict(config)
        file = code.pop("config_file", None)
        path, required = (Path(file), True) if file is not None else (Path(DEFAULT_FILE), False)
    elif config is None:
        path, required = Path(DEFAULT_FILE), False
    elif isinstance(config, (str, Path)):
        path, required = Path(config), True
    else:
        raise ConfigError(f"config must be a path, a dict or None, not {type(config).__name__}")
    if path.exists():
        file_layer = _read_yaml(path)
    elif required:
        raise ConfigError(f"config file {path} does not exist")
    else:
        file_layer = {}
    layers = [(str(path), file_layer), ("env", _env_layer(environ)), ("code", code)]
    for name, layer in layers:
        if bad := _unknown(Settings, layer):
            raise ConfigError(f"unknown setting {', '.join(bad)} in {name}")
    return layers


def _validate(layers: list[tuple[str, dict[str, Any]]]) -> Settings:
    merged: dict[str, Any] = {}
    for _, layer in layers:
        merged = _merge(merged, layer)
    try:
        return Settings.model_validate(merged)
    except pydantic.ValidationError as exc:
        err = exc.errors()[0]
        loc = tuple(p for p in err["loc"] if isinstance(p, str))
        key = ".".join(loc)
        source = next((n for n, layer in reversed(layers) if _has(layer, loc)), "defaults")
        value = _get(merged, loc) if _has(merged, loc) else None
        raise ConfigError(f"setting {key} = {value!r} from {source}: {err['msg']}") from None


# --- memory.md: what the project remembers ---------------------------------------------------------------------

FRONT_KEYS = ("types", "areas", "entities", "strict", "review")


@dataclass
class Project:
    """memory.md as loaded: types, subjects, areas, `strict`, the project's `review` (None = not set there), and the
    body as the extraction prompt."""

    path: Path
    types: dict[str, TypeSpec]
    entities: dict[str, dict[str, bool]] = field(default_factory=dict)
    areas: dict[str, str] = field(default_factory=dict)
    strict: bool = False
    review: str | None = None
    prompt: str = ""


def _split(text: str, path: Path) -> tuple[Any, str]:
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ConfigError(f"{path}: the frontmatter opened with --- is never closed")
    try:
        front = yaml.safe_load("\n".join(lines[1:end]))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: the frontmatter is not valid YAML: {exc}") from None
    return front, "\n".join(lines[end + 1:])


def _entities(raw: Any, path: Path) -> dict[str, dict[str, bool]]:
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: entities must map a subject type to isolate or tag")
    out = {}
    for name, mode in raw.items():
        if mode in (None, "isolate"):
            out[str(name)] = {"isolate": True, "require_filter": False}
        elif mode == "tag":
            out[str(name)] = {"isolate": False, "require_filter": False}
        elif (isinstance(mode, dict) and set(mode) <= {"isolate", "require_filter"}
              and all(isinstance(v, bool) for v in mode.values())):
            out[str(name)] = {"isolate": mode.get("isolate", True), "require_filter": mode.get("require_filter", False)}
        else:
            raise ConfigError(f"{path}: entities.{name} = {mode!r}: use isolate, tag or "
                              "{isolate: true/false, require_filter: true/false}")
    return out


def read_project(path: Path) -> Project:
    """memory.md at `path`, or `ConfigError` naming the file and the key."""
    if not path.is_file():
        raise ConfigError(f"memory file not found: {path.resolve()}")
    front, body = _split(path.read_text(encoding="utf-8"), path)
    if front is None:
        front = {}
    if not isinstance(front, dict):
        raise ConfigError(f"{path}: the frontmatter must be a mapping of keys, not a {type(front).__name__}")
    if unknown := [k for k in front if k not in FRONT_KEYS]:
        raise ConfigError(f"{path}: unknown key {unknown[0]!r} (allowed: {', '.join(FRONT_KEYS)})")
    types = front.get("types")
    if not types:
        raise ConfigError(f"{path} declares no types: add a `types:` mapping to its frontmatter")
    if not isinstance(types, dict):
        raise ConfigError(f"{path}: types must be a mapping of type name to template or options")
    areas = front.get("areas") or {}
    if not isinstance(areas, dict):
        raise ConfigError(f"{path}: areas must map an area id to its description")
    for area, text in areas.items():
        if text is not None and not isinstance(text, str):
            raise ConfigError(f"{path}: areas.{area} must be a text description")
    strict = front.get("strict", False)
    if not isinstance(strict, bool):
        raise ConfigError(f"{path}: strict must be true or false")
    review = front.get("review")
    if review is not None and review not in ("none", "workspace", "all"):
        raise ConfigError(f"{path}: review = {review!r}: use none, workspace or all")
    return Project(path=path, types={str(n): build_type(n, spec) for n, spec in types.items()},
                   entities=_entities(front.get("entities") or {}, path),
                   areas={str(a): t or "" for a, t in areas.items()}, strict=strict, review=review,
                   prompt=body.strip())

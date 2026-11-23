"""`MemhubBackend`: memhub-lite as the reviewed store under a deepagents agent's `/memories/` (issue #13).

    from deepagents import create_deep_agent
    from deepagents.backends import CompositeBackend, StateBackend

    memory = Memory(db=pool, llm=AzureChatOpenAI(...), embedder=AzureOpenAIEmbeddings(...))
    backend = CompositeBackend(default=StateBackend(), routes={"/memories/": MemhubBackend(
        memory, workspace_from=lambda ctx: ctx["plant"], user_from=lambda ctx: ctx["user"])})
    agent = create_deep_agent(model=AzureChatOpenAI(...), backend=backend)
    agent.invoke({"messages": [...]}, context={"plant": "plant-7", "user": "anna"})

The agent keeps its usual tools - `ls`, `read_file`, `grep`, `glob`, `write_file`, `edit_file` - over two folders
that exist only in its view: the caller's own memory (`user/{user_id}/`) and the workspace's (`team/{workspace_id}/`).
Each holds a `README.md`, a `general.md` and one `<isolate type>/<ID>.md` per subject (`machine/P-101.md`). Every
read is rendered from the database (`Memory.render`) and every write goes to it (`Memory.write_page`); nothing is
written to disk. A write answers one line per changed line: `saved`, `pending review`, `widened`, `removed`,
`archived`, `flag`, `refused`, or `no change`.

Only public `memhub_lite` names are used here; this file maps the deepagents backend protocol (0.7.x) onto them.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from deepagents.backends.protocol import (
    BackendProtocol,
    DeleteResult,
    EditResult,
    FileDownloadResponse,
    FileUploadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents.backends.utils import (
    _glob_search_files,
    compile_grep_include_glob,
    create_file_data,
    normalize_read_bounds,
    perform_string_replacement,
)

from memhub_lite import Memory, NotFound, ValidationError

NOT_FOUND = "not found"
READ_ONLY = "memory pages are rebuilt from the database: change lines with edit_file"
AGENT_ID = "deepagents"
_LISTED = re.compile(r"^- (\S+\.md): ", re.MULTILINE)  # a README line: `- machine/P-101.md: 3 memories, last ...`


class _Reported:
    """A write or edit result whose `path` carries the result lines. deepagents 0.7 tells the agent only
    `Updated file {res.path}`, and `CompositeBackend` sets `res.path` to the routed path afterwards: the lines are
    appended again whenever `path` is set, so they reach the agent either way."""

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "path" and value is not None and getattr(self, "_lines", None):
            value = f"{str(value).split(chr(10))[0]}\n" + "\n".join(self._lines)
        object.__setattr__(self, name, value)


class _WriteResult(_Reported, WriteResult):
    pass


class _EditResult(_Reported, EditResult):
    pass


def _reported(cls: type, path: str, lines: list[str], **extra: Any) -> Any:
    res = cls(**extra)
    object.__setattr__(res, "_lines", lines)
    res.path = path
    return res


def _value(resolver: Any, context: Any) -> str | None:
    value = resolver(context) if callable(resolver) else resolver
    return None if value is None else str(value)


def graph_messages() -> list[dict[str, Any]]:
    """The agent's conversation, read from the graph state the way deepagents' `StateBackend` reads its files."""
    try:
        from langgraph._internal._constants import CONFIG_KEY_READ
        from langgraph.config import get_config

        read = get_config().get("configurable", {}).get(CONFIG_KEY_READ)
    except Exception:  # noqa: BLE001 - outside a graph run there is no conversation
        return []
    if read is None:
        return []
    roles = {"human": "user", "ai": "assistant"}
    out = []
    for m in read("messages", True) or []:
        role = roles.get(getattr(m, "type", None))
        content = getattr(m, "content", None)
        if isinstance(content, list):  # content blocks: keep the text ones
            content = " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        if role and isinstance(content, str) and content:
            out.append({"role": role, "content": content})
    return out


class MemhubBackend(BackendProtocol):
    """deepagents' backend protocol over `Memory`. `workspace_from` / `user_from`: a fixed id, or a callable over the
    run's `runtime.context`. `user_folder` / `team_folder`: where the two folders sit, as templates over `{user_id}`
    and `{workspace_id}`. `messages_from`: where the conversation is read for the quote check (default: the graph
    state). `roles`: passed on every call (an approver's agent)."""

    def __init__(self, memory: Memory, *, workspace_from: Any, user_from: Any, user_folder: str = "user/{user_id}",
                 team_folder: str = "team/{workspace_id}", roles: list[str] | None = None,
                 messages_from: Callable[[], list[dict[str, Any]]] | None = None) -> None:
        self.memory = memory
        self.workspace_from, self.user_from = workspace_from, user_from
        self.user_folder, self.team_folder = user_folder, team_folder
        self.roles = roles
        self.messages_from = messages_from or graph_messages

    # --- who and where ----------------------------------------------------------------------------------------

    def _ids(self) -> dict[str, Any]:
        try:
            from langgraph.config import get_config
            from langgraph.runtime import get_runtime

            context = get_runtime().context
            configurable = get_config().get("configurable", {})
        except Exception:  # noqa: BLE001 - called outside a graph run (scripts, tests)
            context, configurable = None, {}
        thread = str(configurable.get("thread_id") or AGENT_ID)
        return dict(workspace_id=_value(self.workspace_from, context), user_id=_value(self.user_from, context),
                    run_id=thread, agent_id=AGENT_ID, **({"roles": self.roles} if self.roles is not None else {}))

    def _folders(self, ids: dict[str, Any]) -> dict[str, bool]:
        """Each folder path -> personal?; an id that would escape its folder, or two equal paths, are refused."""
        for key in ("user_id", "workspace_id"):
            value = ids.get(key) or ""
            if "/" in value or ".." in value or not value.strip():
                raise ValidationError(f"{key} {value!r} cannot name a folder")
        out: dict[str, bool] = {}
        for template, personal in ((self.user_folder, True), (self.team_folder, False)):
            path = template.format(user_id=ids["user_id"], workspace_id=ids["workspace_id"]).strip("/")
            if not path or path in out:
                raise ValidationError(f"the user and team folders must be two different paths, got {path!r} twice")
            out[path] = personal
        return out

    def _resolve(self, path: str) -> tuple[dict[str, Any], str | None, bool, str]:
        """(ids, the folder path or None, personal?, the rest of the path inside the folder)."""
        ids = self._ids()
        clean = path.strip("/")
        for folder, personal in self._folders(ids).items():
            if clean == folder or clean.startswith(folder + "/"):
                return ids, folder, personal, clean[len(folder):].strip("/")
        return ids, None, False, clean

    def _files(self, ids: dict[str, Any]) -> dict[str, str]:
        """Every page the caller can see, by its path inside the backend (`/team/plant-7/machine/P-101.md`)."""
        files = {}
        for folder, personal in self._folders(ids).items():
            readme = self.memory.render("README.md", personal=personal, **ids).text
            files[f"/{folder}/README.md"] = readme
            for page in _LISTED.findall(readme):
                files[f"/{folder}/{page}"] = self.memory.render(page, personal=personal, **ids).text
        return files

    # --- reads ------------------------------------------------------------------------------------------------

    def ls(self, path: str) -> LsResult:
        try:
            ids = self._ids()
            clean = path.strip("/")
            folders = self._folders(ids)
            dirs = sorted({f[len(clean):].strip("/").split("/")[0] for f in folders
                           if (not clean or f.startswith(clean + "/")) and f != clean})
            if dirs:
                prefix = f"/{clean}/" if clean else "/"
                return LsResult(entries=[{"path": f"{prefix}{d}/", "is_dir": True} for d in dirs])
            inside = f"/{clean}/"
            names = sorted({p[len(inside):].split("/")[0] + ("/" if "/" in p[len(inside):] else "")
                            for p in self._files(ids) if p.startswith(inside)})
            if not names:
                return LsResult(error=NOT_FOUND)
            return LsResult(entries=[{"path": inside + n, "is_dir": n.endswith("/")} for n in names])
        except ValidationError as exc:
            return LsResult(error=str(exc))

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        try:
            ids, folder, personal, rest = self._resolve(file_path)
            if folder is None:
                return ReadResult(error=NOT_FOUND)
            text = self.memory.render(rest, personal=personal, **ids).text
        except NotFound:
            return ReadResult(error=NOT_FOUND)
        except ValidationError as exc:
            return ReadResult(error=str(exc))
        offset, limit = normalize_read_bounds(offset, limit)
        if limit == 0:
            return ReadResult(no_lines_requested=True)
        lines = text.splitlines()
        # a memory page is served whole from `offset`: a page cut at read_file's default 100 lines and written back
        # whole would read as lines removed (write_page refuses a text that says it was read in part)
        window = lines[offset:]
        if not window:
            return ReadResult(file_data=create_file_data(""))
        end = offset + len(window)
        return ReadResult(file_data=create_file_data("\n".join(window)), total_lines=len(lines), start_line=offset + 1,
                          end_line=end, next_offset=end if end < len(lines) else None)

    def grep(self, pattern: str, path: str | None = None, glob: str | None = None, *,
             max_count: int | None = None) -> GrepResult:
        """Literal text (not a regex) over every page, as deepagents' own backends do."""
        try:
            files = self._files(self._ids())
        except ValidationError as exc:
            return GrepResult(error=str(exc))
        root = "/" + (path or "/").strip("/")
        include = compile_grep_include_glob(glob) if glob else None
        matches = []
        for p, text in sorted(files.items()):
            if not (root == "/" or p == root or p.startswith(root.rstrip("/") + "/")):
                continue
            if include is not None and not include(p):
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if pattern in line:
                    matches.append({"path": p, "line": n, "text": line})
                    if max_count is not None and len(matches) >= max_count:
                        return GrepResult(matches=matches)
        return GrepResult(matches=matches)

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        try:
            files = {p: create_file_data(t) for p, t in self._files(self._ids()).items()}
            found = _glob_search_files(files, pattern, path or "/")
        except Exception as exc:  # noqa: BLE001 - a refused pattern is a result, as in deepagents' own backends
            return GlobResult(error=str(exc))
        if found == "No files found":
            return GlobResult(matches=[])
        return GlobResult(matches=[{"path": p, "is_dir": False} for p in found.split("\n")])

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        out = []
        for p in paths:
            res = self.read(p, 0, 10**9)
            if res.error:
                out.append(FileDownloadResponse(path=p, error="file_not_found"))
            else:
                text = res.file_data["content"] if res.file_data else ""
                out.append(FileDownloadResponse(path=p, content=(text + "\n").encode("utf-8")))
        return out

    # --- writes -----------------------------------------------------------------------------------------------

    def _change(self, file_path: str, new_text: Callable[[str | None], tuple[str, int] | EditResult], *, edit: bool,
                cls: type) -> Any:
        try:
            ids, folder, personal, rest = self._resolve(file_path)
            if folder is None:
                return cls(error=NOT_FOUND)
            try:
                current = self.memory.render(rest, personal=personal, **ids).text
            except NotFound:
                current = None  # a page for a new subject, or not a page at all: write_page decides
            done = new_text(current)
            if not isinstance(done, tuple):
                return done
            text, occurrences = done
            changes = self.memory.write_page(rest, text, personal=personal, edit=edit,
                                             messages=self.messages_from(), **ids)
        except ValidationError as exc:
            return cls(error=str(exc))
        extra = {"occurrences": occurrences} if cls is _EditResult else {}
        return _reported(cls, file_path, [c.line for c in changes], **extra)

    def write(self, file_path: str, content: str) -> WriteResult:
        return self._change(file_path, lambda _current: (content, 1), edit=False, cls=_WriteResult)

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:
        def apply(current: str | None) -> tuple[str, int] | EditResult:
            if current is None:
                return EditResult(error=NOT_FOUND)
            done = perform_string_replacement(current, old_string, new_string, replace_all)
            return EditResult(error=done) if isinstance(done, str) else (done[0], done[1])

        return self._change(file_path, apply, edit=True, cls=_EditResult)

    def delete(self, file_path: str) -> DeleteResult:
        return DeleteResult(error=READ_ONLY)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return [FileUploadResponse(path=p, error=READ_ONLY) for p, _ in files]

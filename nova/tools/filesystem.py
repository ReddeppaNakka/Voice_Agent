"""Filesystem tool (LOCAL). Every path is validated by :class:`PathGuard` before use."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.llm.base import ChatMessage, GenerationOptions
from nova.security.confirmation import ConfirmationRequest
from nova.security.risk_levels import RiskLevel
from nova.security.sandbox import PathGuard, SandboxViolation
from nova.tools.base import Tool, ToolContext, ToolResult

Action = Literal["find", "list", "read", "summarize", "open", "create", "write", "append", "delete"]
CRITICAL_FILE_COUNT = 10
_TEXT_SUFFIXES = {".txt", ".md", ".py", ".json", ".yaml", ".yml", ".csv", ".log", ".rst", ".toml", ".ini", ".cfg", ".html", ".xml"}


def _count_files(path: Path, limit: int = 5000) -> tuple[int, list[str]]:
    names: list[str] = []
    n = 0
    for p in path.rglob("*"):
        if p.is_file():
            n += 1
            if len(names) < 25:
                names.append(str(p.relative_to(path)))
            if n >= limit:
                break
    return n, names


def _to_trash_or_remove(path: Path) -> str:
    try:
        from send2trash import send2trash  # type: ignore[import-not-found]

        send2trash(str(path))
        return "recycle bin"
    except ImportError:
        pass
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
    return "permanently"


class FileSystemInput(BaseModel):
    action: Action = "find"
    path: str | None = Field(default=None, description="File or directory path.")
    query: str | None = Field(default=None, description="Search words for 'find'.")
    content: str | None = Field(default=None, description="Text for create/write/append.")
    limit: int = Field(default=10, ge=1, le=100)
    chars: int = Field(default=2000, ge=100, le=20000, description="How many characters to read.")


class FileSystemTool(Tool):
    name = "filesystem"
    description = "Find, list, read, summarize, open, create and delete files inside the allowed folders."
    input_model = FileSystemInput
    risk_level = RiskLevel.LOW
    examples = (
        "find my resume",
        "open the project folder",
        "read the readme file",
        "summarize the meeting notes document",
        "create a file called ideas.txt with hello world",
        "delete the temp folder",
    )

    def __init__(self, config: NovaConfig | None = None) -> None:
        self._config = config
        self._guard: PathGuard | None = None
        if config is not None:
            self._guard = PathGuard(config.security, extra_allowed=[config.paths.data_dir, config.paths.transcripts_dir])

    # ------------------------------------------------------------------ risk
    def effective_risk(self, params: dict[str, Any]) -> RiskLevel:
        action = params.get("action", "find")
        if action == "delete":
            info = self._delete_impact(params.get("path"))
            return RiskLevel.CRITICAL if info["is_dir"] or info["count"] > CRITICAL_FILE_COUNT else RiskLevel.HIGH
        if action in ("create", "write", "append"):
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    def _delete_impact(self, raw: str | None) -> dict[str, Any]:
        info: dict[str, Any] = {"path": raw or "", "is_dir": False, "count": 0, "names": [], "exists": False}
        if not raw:
            return info
        try:
            path = self._guard.resolve(raw) if self._guard else Path(raw).expanduser().resolve()
        except SandboxViolation:
            return info
        if not path.exists():
            return info
        info["exists"] = True
        info["path"] = str(path)
        if path.is_dir():
            info["is_dir"] = True
            info["count"], info["names"] = _count_files(path)
        else:
            info["count"], info["names"] = 1, [path.name]
        return info

    def confirmation_request(self, params: dict[str, Any]) -> ConfirmationRequest | None:
        action = params.get("action", "find")
        if action == "delete":
            info = self._delete_impact(params.get("path"))
            risk = self.effective_risk(params)
            if not info["exists"]:
                return ConfirmationRequest(self.name, risk, f"This will delete '{info['path']}'.", params=params)
            where = str(Path(info["path"]).parent) if not info["is_dir"] else info["path"]
            n = info["count"]
            summary = f"This will delete {n} file{'s' if n != 1 else ''} from {where}."
            if info["is_dir"]:
                summary = f"This will delete the folder {Path(info['path']).name} and {n} file{'s' if n != 1 else ''} inside {where}."
            return ConfirmationRequest(self.name, risk, summary, impact=list(info["names"]), params=params)
        if action in ("write", "create", "append"):
            return ConfirmationRequest(self.name, RiskLevel.MEDIUM, f"This will {action} the file {params.get('path')}.", params=params)
        return None

    # ------------------------------------------------------------------ run
    def run(self, params: FileSystemInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        guard = ctx.container.path_guard
        try:
            return getattr(self, f"_{params.action}")(params, guard, ctx)
        except SandboxViolation as e:
            return ToolResult.fail(f"I can't touch that location. {e}", sandbox_violation=True)
        except PermissionError as e:
            return ToolResult.fail(f"Permission denied: {e}")
        except FileNotFoundError as e:
            return ToolResult.fail(f"I couldn't find that file: {e.filename or e}")

    def _resolve(self, raw: str | None, guard: PathGuard) -> Path:
        if not raw:
            raise FileNotFoundError("no path given")
        return guard.resolve(raw)

    def _find(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        query = (p.query or p.path or "").strip()
        if not query:
            return ToolResult.fail("What file should I look for?", needs_clarification=True)
        paths: list[Path] = []
        try:
            paths = list(ctx.container.rag.find_files(query, limit=p.limit))
        except Exception:  # noqa: BLE001 - RAG optional; fall back to a plain walk
            paths = self._walk_find(query, guard, ctx, p.limit)
        if not paths:
            return ToolResult.ok(f"I couldn't find any file matching {query}.", files=[], count=0)
        names = ", ".join(Path(x).name for x in paths[:3])
        more = f", and {len(paths) - 3} more" if len(paths) > 3 else ""
        return ToolResult.ok(f"I found {len(paths)} file{'s' if len(paths) != 1 else ''}: {names}{more}.",
                             files=[str(x) for x in paths], count=len(paths))

    def _walk_find(self, query: str, guard: PathGuard, ctx: ToolContext, limit: int) -> list[Path]:
        roots = [ctx.container.config.paths.documents_dir, ctx.container.config.paths.data_dir]
        words = [w.lower() for w in query.split() if len(w) > 1]
        out: list[Path] = []
        for root in roots:
            if not root.exists():
                continue
            for path in root.rglob("*"):
                if path.is_file() and guard.is_allowed(path) and all(w in path.name.lower() for w in words):
                    out.append(path)
                    if len(out) >= limit:
                        return out
        return out

    def _list(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        path = self._resolve(p.path or str(ctx.container.config.paths.documents_dir), guard)
        if not path.is_dir():
            return ToolResult.fail(f"{path.name} is not a folder.")
        entries = sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        items = [{"name": e.name, "is_dir": e.is_dir(), "size": e.stat().st_size if e.is_file() else None} for e in entries[:200]]
        if not items:
            return ToolResult.ok(f"The folder {path.name} is empty.", path=str(path), entries=[], count=0)
        names = ", ".join(i["name"] for i in items[:5])
        more = f", and {len(items) - 5} more" if len(items) > 5 else ""
        return ToolResult.ok(f"{path.name} has {len(items)} item{'s' if len(items) != 1 else ''}: {names}{more}.",
                             path=str(path), entries=items, count=len(items))

    def _read_text(self, path: Path, chars: int) -> str:
        if path.suffix.lower() in (".pdf", ".docx"):
            raise ValueError("binary document")
        with path.open("r", encoding="utf-8", errors="replace") as f:
            return f.read(chars)

    def _read(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        path = self._resolve(p.path, guard)
        if not path.is_file():
            return ToolResult.fail(f"{path.name} is not a file.")
        try:
            text = self._read_text(path, p.chars)
        except ValueError:
            try:
                doc = ctx.container.rag.summarize_source(path)
                text = doc.text[: p.chars]
            except Exception as e:  # noqa: BLE001
                return ToolResult.fail(f"I can't read {path.name} as text. ({type(e).__name__})")
        truncated = path.stat().st_size > len(text.encode("utf-8", "replace"))
        spoken = text.strip()[:400]
        return ToolResult.ok(f"Here's the start of {path.name}: {spoken}", path=str(path), content=text, truncated=truncated)

    def _summarize(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        path = self._resolve(p.path, guard)
        if not path.is_file():
            return ToolResult.fail(f"{path.name} is not a file.")
        title, text = path.name, ""
        try:
            doc = ctx.container.rag.summarize_source(path)
            title, text = doc.title or path.name, doc.text
        except Exception:  # noqa: BLE001 - RAG unavailable; read plain text
            try:
                text = self._read_text(path, 12000)
            except (ValueError, OSError) as e:
                return ToolResult.fail(f"I can't read {path.name}. ({type(e).__name__})")
        if not text.strip():
            return ToolResult.fail(f"{path.name} is empty.")
        messages = [
            ChatMessage("system", "You summarise documents for a voice assistant. Reply in exactly three short spoken sentences, no markdown, no lists."),
            ChatMessage("user", f"Summarise this document titled '{title}':\n\n{text[:6000]}"),
        ]
        try:
            resp = ctx.container.llm.provider.chat(messages, GenerationOptions(temperature=0.2))
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"The local model isn't available to summarise right now. ({type(e).__name__})")
        summary = " ".join(resp.content.split())
        result = ToolResult.ok(f"{summary} That's from {title}.", path=str(path), title=title, summary=summary)
        result.citations = [str(path)]
        return result

    def _open(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        path = self._resolve(p.path, guard)
        if not path.exists():
            return ToolResult.fail(f"I couldn't find {path.name}.")
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])  # noqa: S603,S607
            else:
                subprocess.Popen(["xdg-open", str(path)])  # noqa: S603,S607
        except OSError as e:
            return ToolResult.fail(f"I couldn't open {path.name}: {e}")
        return ToolResult.ok(f"Opening {path.name}.", path=str(path))

    def _write_impl(self, p: FileSystemInput, guard: PathGuard, mode: str) -> ToolResult:
        path = self._resolve(p.path, guard)
        if path.is_dir():
            return ToolResult.fail(f"{path.name} is a folder, not a file.")
        if mode == "x" and path.exists():
            return ToolResult.fail(f"{path.name} already exists. Say 'write' to overwrite it.")
        path.parent.mkdir(parents=True, exist_ok=True)
        content = p.content or ""
        with path.open("a" if mode == "a" else "w", encoding="utf-8") as f:
            f.write(content)
        verb = {"x": "Created", "w": "Saved", "a": "Appended to"}[mode]
        return ToolResult.ok(f"{verb} {path.name}.", path=str(path), bytes=len(content.encode("utf-8")))

    def _create(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        return self._write_impl(p, guard, "x")

    def _write(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        return self._write_impl(p, guard, "w")

    def _append(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        return self._write_impl(p, guard, "a")

    def _delete(self, p: FileSystemInput, guard: PathGuard, ctx: ToolContext) -> ToolResult:
        path = self._resolve(p.path, guard)
        if not path.exists():
            return ToolResult.fail(f"{path.name} doesn't exist.")
        if path == Path.home().resolve() or path in (ctx.container.config.paths.data_dir.resolve(),):
            return ToolResult.fail("I won't delete that folder; it's too important.")
        count, names = _count_files(path) if path.is_dir() else (1, [path.name])
        how = _to_trash_or_remove(path)
        what = f"the folder {path.name} with {count} file{'s' if count != 1 else ''}" if count != 1 or path.suffix == "" and not names else path.name
        return ToolResult.ok(f"Deleted {what}{' to the recycle bin' if how == 'recycle bin' else ''}.",
                             path=str(path), count=count, files=names, method=how)


__all__ = ["FileSystemTool", "FileSystemInput"]

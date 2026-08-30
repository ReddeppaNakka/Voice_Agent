"""Git (LOCAL, subprocess with argv lists) and GitHub (OPTIONAL ONLINE, api.github.com)."""
from __future__ import annotations

import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.app.config import NovaConfig
from nova.security.risk_levels import RiskLevel
from nova.security.sandbox import SandboxViolation
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.web_search import OFFLINE_MESSAGE, USER_AGENT

GIT_TIMEOUT = 20.0


def run_git(args: list[str], cwd: Path, timeout: float = GIT_TIMEOUT) -> tuple[int, str, str]:
    """Run ``git <args>`` without a shell. Returns (code, stdout, stderr)."""
    try:
        proc = subprocess.run(  # noqa: S603
            ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        return 127, "", "git is not installed or not on PATH"
    except subprocess.TimeoutExpired:
        return 124, "", f"git timed out after {timeout:.0f}s"
    return proc.returncode, proc.stdout, proc.stderr


class GitInput(BaseModel):
    action: Literal["status", "log", "branch", "diff", "summary"] = "status"
    path: str | None = Field(default=None, description="Repository folder; defaults to the project root.")
    limit: int = Field(default=5, ge=1, le=50)


class GitTool(Tool):
    name = "git"
    description = "Read-only git status, recent commits, branches and diff stats for a local repository."
    input_model = GitInput
    risk_level = RiskLevel.LOW
    examples = ("what's the git status", "show the last five commits", "which branch am I on", "summarize this repository")

    def __init__(self, default_path: Path | None = None) -> None:
        self._default = default_path

    def run(self, params: GitInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        raw = params.path or (str(self._default) if self._default else str(Path.cwd()))
        try:
            path = ctx.container.path_guard.resolve(raw)
        except SandboxViolation as e:
            return ToolResult.fail(f"I can't access that folder. {e}", sandbox_violation=True)
        if not path.is_dir():
            return ToolResult.fail(f"{path} is not a folder.")
        code, out, err = run_git(["rev-parse", "--show-toplevel"], path)
        if code != 0:
            return ToolResult.fail(f"{path.name} isn't a git repository." if code != 127 else err)
        root = Path(out.strip())
        return getattr(self, f"_{params.action}")(params, root)

    def _status(self, p: GitInput, root: Path) -> ToolResult:
        code, out, err = run_git(["status", "--porcelain=v1", "--branch"], root)
        if code != 0:
            return ToolResult.fail(err.strip() or "git status failed")
        lines = out.splitlines()
        branch = lines[0][3:].split("...")[0] if lines and lines[0].startswith("##") else "unknown"
        changes = [ln for ln in lines[1:] if ln.strip()]
        staged = sum(1 for ln in changes if ln[0] not in " ?")
        unstaged = sum(1 for ln in changes if len(ln) > 1 and ln[1] not in " ?")
        untracked = sum(1 for ln in changes if ln.startswith("??"))
        if not changes:
            spoken = f"On branch {branch}, working tree clean."
        else:
            spoken = f"On branch {branch}: {staged} staged, {unstaged} modified and {untracked} untracked files."
        return ToolResult.ok(spoken, branch=branch, staged=staged, unstaged=unstaged, untracked=untracked, files=[ln[3:] for ln in changes], root=str(root))

    def _log(self, p: GitInput, root: Path) -> ToolResult:
        code, out, err = run_git(["log", f"-{p.limit}", "--pretty=format:%h%x1f%an%x1f%ar%x1f%s"], root)
        if code != 0:
            return ToolResult.fail(err.strip() or "no commits yet")
        commits = [dict(zip(("hash", "author", "when", "subject"), ln.split("\x1f"))) for ln in out.splitlines() if ln]
        if not commits:
            return ToolResult.ok("There are no commits yet.", commits=[])
        spoken = " ".join(f"{c['subject']}, {c['when']}." for c in commits[:3])
        return ToolResult.ok(f"Last {len(commits)} commits: {spoken}", commits=commits, root=str(root))

    def _branch(self, p: GitInput, root: Path) -> ToolResult:
        code, out, err = run_git(["branch", "--list", "--no-color"], root)
        if code != 0:
            return ToolResult.fail(err.strip() or "git branch failed")
        branches = [ln[2:].strip() for ln in out.splitlines() if ln.strip()]
        current = next((ln[2:].strip() for ln in out.splitlines() if ln.startswith("*")), "")
        return ToolResult.ok(f"You're on {current or 'no branch'}; {len(branches)} branch{'es' if len(branches) != 1 else ''} in total.", current=current, branches=branches)

    def _diff(self, p: GitInput, root: Path) -> ToolResult:
        code, out, err = run_git(["diff", "--stat"], root)
        if code != 0:
            return ToolResult.fail(err.strip() or "git diff failed")
        lines = [ln for ln in out.splitlines() if ln.strip()]
        if not lines:
            return ToolResult.ok("No unstaged changes.", files=[], summary="")
        return ToolResult.ok(f"Changes: {lines[-1].strip()}.", files=[ln.strip() for ln in lines[:-1]], summary=lines[-1].strip())

    def _summary(self, p: GitInput, root: Path) -> ToolResult:
        status = self._status(p, root)
        log = self._log(p, root)
        _, count_out, _ = run_git(["rev-list", "--count", "HEAD"], root)
        _, remote_out, _ = run_git(["remote", "get-url", "origin"], root)
        total = count_out.strip() or "0"
        last = log.data.get("commits", [{}])[0].get("subject", "none") if log.success else "none"
        spoken = f"{root.name}: {status.output} {total} commits in total; latest is {last}."
        return ToolResult.ok(spoken, repo=root.name, root=str(root), remote=remote_out.strip(), total_commits=total, **status.data, commits=log.data.get("commits", []))


# --------------------------------------------------------------------------- GitHub (online)
class GitHubProvider(ABC):
    name = "base"

    @abstractmethod
    def repos(self, user: str | None, limit: int) -> list[dict[str, Any]]: ...

    @abstractmethod
    def repo(self, full_name: str) -> dict[str, Any]: ...


class GitHubApiProvider(GitHubProvider):
    name = "github"
    base = "https://api.github.com"

    def __init__(self, token: str | None = None, timeout: float = 10.0) -> None:
        self._token, self.timeout = token, timeout

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        import httpx

        headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        r = httpx.get(self.base + path, params=params, headers=headers, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def repos(self, user: str | None, limit: int) -> list[dict[str, Any]]:
        path = "/user/repos" if (self._token and not user) else f"/users/{user}/repos"
        if not user and not self._token:
            raise LookupError("No GitHub user given and no token configured.")
        data = self._get(path, {"sort": "updated", "per_page": limit})
        return [_slim(r) for r in data]

    def repo(self, full_name: str) -> dict[str, Any]:
        return _slim(self._get(f"/repos/{full_name}"))


def _slim(r: dict[str, Any]) -> dict[str, Any]:
    return {"name": r.get("full_name") or r.get("name"), "description": r.get("description") or "", "stars": r.get("stargazers_count", 0),
            "language": r.get("language") or "", "updated": r.get("updated_at") or "", "url": r.get("html_url") or "",
            "open_issues": r.get("open_issues_count", 0), "forks": r.get("forks_count", 0), "private": r.get("private", False)}


class MockGitHubProvider(GitHubProvider):
    name = "mock"

    def repos(self, user: str | None, limit: int) -> list[dict[str, Any]]:
        u = user or "octocat"
        return [{"name": f"{u}/nova", "description": "Local voice agent", "stars": 42, "language": "Python", "updated": "2026-08-20T10:00:00Z", "url": f"https://github.com/{u}/nova", "open_issues": 3, "forks": 5, "private": False},
                {"name": f"{u}/dotfiles", "description": "Config files", "stars": 2, "language": "Shell", "updated": "2026-07-01T10:00:00Z", "url": f"https://github.com/{u}/dotfiles", "open_issues": 0, "forks": 0, "private": False}][:limit]

    def repo(self, full_name: str) -> dict[str, Any]:
        return {"name": full_name, "description": "Mock repository", "stars": 10, "language": "Python", "updated": "2026-08-01T00:00:00Z", "url": f"https://github.com/{full_name}", "open_issues": 1, "forks": 2, "private": False}


class GitHubInput(BaseModel):
    action: Literal["repos", "repo"] = "repos"
    user: str | None = Field(default=None, description="GitHub username (defaults to the token owner).")
    repo: str | None = Field(default=None, description="'owner/name' for the repo summary.")
    limit: int = Field(default=5, ge=1, le=20)


class GitHubTool(Tool):
    name = "github"
    description = "Latest GitHub repositories for a user, or a summary of one repository. Needs internet."
    input_model = GitHubInput
    risk_level = RiskLevel.LOW
    requires_online = True
    examples = ("show my latest github repos", "summarize the github repo python/cpython", "what are torvalds' recent repositories")

    def __init__(self, config: NovaConfig | None = None, provider: GitHubProvider | None = None) -> None:
        self._config = config
        self._provider = provider

    def _get_provider(self, ctx: ToolContext) -> GitHubProvider:
        if self._provider is None:
            cfg = ctx.container.config
            if cfg.online.search_provider == "mock":
                self._provider = MockGitHubProvider()
            else:
                self._provider = GitHubApiProvider(ctx.container.secrets.get(cfg.online.github_token_env))
        return self._provider

    def run(self, params: GitHubInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        if not ctx.container.online.is_connected():
            return ToolResult(success=False, output=OFFLINE_MESSAGE, error="offline", source="online")
        provider = self._get_provider(ctx)
        try:
            if params.action == "repo":
                if not params.repo:
                    return ToolResult(success=False, output="Which repository? Say owner slash name.", error="no repo", data={"needs_clarification": True}, source="online")
                r = provider.repo(params.repo)
                spoken = f"{r['name']}: {r['description'] or 'no description'}. {r['stars']} stars, {r['open_issues']} open issues, mainly {r['language'] or 'unknown language'}."
                return ToolResult(success=True, output=spoken, data={"repo": r}, source="online", citations=[r["url"]] if r.get("url") else [])
            repos = provider.repos(params.user, params.limit)
        except LookupError as e:
            return ToolResult(success=False, output=str(e), error=str(e), data={"needs_clarification": True}, source="online")
        except Exception as e:  # noqa: BLE001
            return ToolResult(success=False, output="I couldn't reach GitHub right now.", error=f"{type(e).__name__}: {e}", source="online")
        if not repos:
            return ToolResult(success=True, output="No repositories found.", data={"repos": []}, source="online")
        names = ", ".join(r["name"].split("/")[-1] for r in repos[:3])
        more = f", and {len(repos) - 3} more" if len(repos) > 3 else ""
        return ToolResult(success=True, output=f"Latest repositories: {names}{more}.", data={"repos": repos}, source="online", citations=[r["url"] for r in repos if r.get("url")])


__all__ = ["GitTool", "GitHubTool", "GitHubProvider", "GitHubApiProvider", "MockGitHubProvider", "run_git"]

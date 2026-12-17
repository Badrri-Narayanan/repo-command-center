"""The repo tools an MCP client (an AI agent) can call. Read-only unless the server was started with --allow-write."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .bulk import BulkRunner
from .explorer import LOG_RANGES, Explorer
from .filters import FILTERS, RepoFilter
from .operations import Operations
from .report import tally
from .repository import Repository
from .workspace import Workspace

STATUS_JOBS = 10
OP_JOBS = 6
MAX_LOG = 100
WRITE_TOOLS = ("fetch", "pull", "sync", "switch")

READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}
# Writes talk to the remote and change the working tree, but never discard work: pull is --ff-only and
# switching refuses to leave uncommitted changes behind.
WRITES = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}

REPO = {"type": "string", "description": "Repo name as list_repos returns it (its path relative to the folder)"}
REPOS = {"type": "array", "items": {"type": "string"}, "minItems": 1, "description": "Repo names from list_repos"}


class ToolInputError(ValueError):
    """Bad arguments or an unknown repo: reported to the agent as a failed tool call, so it can correct itself."""


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    properties: Dict[str, dict]
    run: Callable[[dict], dict]
    required: List[str] = field(default_factory=list)
    annotations: Dict[str, bool] = field(default_factory=lambda: dict(READ_ONLY))

    def spec(self) -> dict:
        schema = {"type": "object", "properties": self.properties, "additionalProperties": False}
        if self.required:
            schema["required"] = self.required
        return {"name": self.name, "title": self.title, "description": self.description, "inputSchema": schema,
                "annotations": {"title": self.title, **self.annotations}}


class RepoTools:
    def __init__(self, workspace: Workspace, operations: Optional[Operations] = None, allow_write: bool = False,
                 clock: Callable[[], float] = time.time):
        self.workspace = workspace
        self.operations = operations or Operations()
        self.allow_write = allow_write
        self.clock = clock
        self._tools = {tool.name: tool for tool in self._read_tools() + (self._write_tools() if allow_write else [])}

    def specs(self) -> List[dict]:
        return [tool.spec() for tool in self._tools.values()]

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def instructions(self) -> str:
        names = ", ".join(WRITE_TOOLS)
        mode = f"{names} are enabled" if self.allow_write else f"read-only: start with --allow-write to enable {names}"
        return (f"Git repositories found under {self.workspace.root}, named by their path relative to it. "
                f"Start with list_repos; its filters find repos that are behind, dirty, ahead or off their default "
                f"branch, and `search` matches a repo or current branch name, such as a ticket key. Mode: {mode}.")

    def _read_tools(self) -> List[Tool]:
        return [
            Tool("list_repos", "List repos",
                 "Status of every repo in the folder: branch, default branch, ahead/behind, uncommitted changes, "
                 "stashes, last commit and last fetch. Filters combine: a repo must match all of them.",
                 {"filters": {"type": "array", "items": {"type": "string", "enum": list(FILTERS)},
                              "description": "Only repos that are all of these"},
                  "name": {"type": "string", "description": "Glob on the repo name, e.g. 'payments-*'"},
                  "search": {"type": "string", "description": "Text the repo name or current branch contains"}},
                 self.list_repos),
            Tool("repo_status", "Repo status", "Status of one repo.", {"repo": REPO}, self.repo_status, ["repo"]),
            Tool("list_branches", "List branches", "Local and remote branches of one repo, newest first, and the "
                 "current branch.", {"repo": REPO}, self.list_branches, ["repo"]),
            Tool("log", "Commit log", "Commits in one repo, newest first.",
                 {"repo": REPO,
                  "range": {"type": "string", "enum": list(LOG_RANGES), "description":
                            "head: the current branch (default); all: every branch; incoming: upstream commits not "
                            "pulled yet; outgoing: local commits not pushed yet"},
                  "query": {"type": "string", "description": "Search commit messages; '@name' searches authors"},
                  "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LOG, "description": "Default 20"}},
                 self.log, ["repo"]),
            Tool("changes", "Uncommitted changes", "Files changed, staged or untracked in one repo's working tree.",
                 {"repo": REPO}, self.changes, ["repo"]),
        ]

    def _write_tools(self) -> List[Tool]:
        def bulk(op: str, title: str, description: str) -> Tool:
            return Tool(op, title, description, {"repos": REPOS}, lambda args: self.run_op(op, args, {}), ["repos"],
                        dict(WRITES))

        return [
            bulk("fetch", "Fetch", "git fetch --all --prune in each repo."),
            bulk("pull", "Pull", "git pull --ff-only on each repo's current branch. Never merges or rebases."),
            bulk("sync", "Morning sync", "Fetch, switch to the default branch and pull --ff-only. A repo with "
                 "uncommitted changes stays on its branch and gets its default branch updated in place."),
            Tool("switch", "Switch branch", "Switch each repo to a local or remote branch. Repos without that "
                 "branch, or with uncommitted changes, are skipped.",
                 {"repos": REPOS, "branch": {"type": "string", "description": "Branch name, e.g. feat/OFF-1234"}},
                 lambda args: self.run_op("checkout", args, {"branch": _string(args, "branch", required=True)}),
                 ["repos", "branch"], dict(WRITES)),
        ]

    def list_repos(self, args: dict) -> dict:
        selector = RepoFilter(_strings(args, "filters"), _string(args, "name"), _string(args, "search"))
        repos = [repo for repo in self.workspace.discover().values() if selector.matches_name(repo.name)]
        now = self.clock()
        statuses = [s.to_dict() for s in BulkRunner(STATUS_JOBS).statuses(repos) if selector.matches(s, now)]
        return {"root": str(self.workspace.root), "repos": statuses}

    def repo_status(self, args: dict) -> dict:
        return self._repo(args).status().to_dict()

    def list_branches(self, args: dict) -> dict:
        return self._repo(args).branches()

    def log(self, args: dict) -> dict:
        limit = args.get("limit", 20)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LOG:
            raise ToolInputError(f"limit must be a whole number from 1 to {MAX_LOG}")
        return Explorer(self._repo(args)).log(_string(args, "range") or "head", _string(args, "query"), 0, limit)

    def changes(self, args: dict) -> dict:
        return Explorer(self._repo(args)).changes()

    def run_op(self, op: str, args: dict, body: dict) -> dict:
        names = _strings(args, "repos")
        if not names:
            raise ToolInputError("repos must list at least one repo")
        repos = [self._resolve(name) for name in dict.fromkeys(names)]
        results = BulkRunner(OP_JOBS).run(self.operations, op, repos, body)
        return {"summary": tally(results),
                "results": [{"repo": repo.name, **result.to_dict()} for repo, result in zip(repos, results)]}

    def _repo(self, args: dict) -> Repository:
        return self._resolve(_string(args, "repo", required=True))

    def _resolve(self, name: str) -> Repository:
        try:
            return self.workspace.resolve(name)
        except LookupError as e:
            raise ToolInputError(f"{e.args[0]} (list_repos shows the names)") from None


def _string(args: dict, key: str, required: bool = False) -> str:
    value: Any = args.get(key, "")
    if not isinstance(value, str):
        raise ToolInputError(f"{key} must be a string")
    if required and not value.strip():
        raise ToolInputError(f"{key} is required")
    return value


def _strings(args: dict, key: str) -> List[str]:
    value: Any = args.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ToolInputError(f"{key} must be a list of strings")
    return value

"""A single git repository and the status snapshot shown on its tile."""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, Optional

from .gitcmd import Git, GitResult

REMOTE = "origin"
LOCAL_PREFIX = "refs/heads/"
REMOTE_PREFIX = f"refs/remotes/{REMOTE}/"
FIELD_SEP = "\x1f"
COMMIT_FORMAT = "%h%x1f%s%x1f%an%x1f%cr%x1f%ct"
PRUNE_FORMAT = ("%(refname)%1f%(objectname)%1f%(upstream:track)%1f%(worktreepath)%1f"
                "%(committerdate:relative)%1f%(contents:subject)")
BRANCH_FORMAT = ("%(refname)%1f%(committerdate:relative)%1f%(objectname:short)%1f%(committerdate:unix)%1f"
                 "%(upstream:short)%1f%(upstream:track)")
BRANCH_FIELDS = BRANCH_FORMAT.count("%1f") + 1
MERGED, GONE = "merged", "gone"
# Files git rewrites when a terminal or IDE changes what a tile shows. Per worktree, then shared by all worktrees.
WORKTREE_STATE_FILES = ("HEAD", "index", "FETCH_HEAD", "ORIG_HEAD", "logs/HEAD")
SHARED_STATE_FILES = ("packed-refs", "logs/refs/stash")
_TRACK_COUNT = re.compile(r"(ahead|behind) (\d+)")

_SSH_URL = re.compile(r"^ssh://(?:[^@/]+@)?(?P<host>[^@:/]+)(?::\d+)?/+(?P<path>.+?)(?:\.git)?/?$")
# scp-like `[user@]host:path`. Without a user the host needs 2+ characters so `C:/code/x` stays a local path.
_SCP_REMOTE = re.compile(r"^(?:[^@/:\s]+@(?P<host>[^@/\\:\s]+)|(?P<bare>[^@/\\:\s]{2,})):(?!//)/*(?P<path>.+?)(?:\.git)?/?$")
_HTTP_REMOTE = re.compile(r"^https?://(?:[^@/]+@)?(.+?)(?:\.git)?/?$")

HostResolver = Callable[[str], Optional[str]]


def web_url(remote: str, resolve_host: Optional[HostResolver] = None) -> Optional[str]:
    """Browser URL for a remote such as git@github.com:org/repo.git (credentials and ports are dropped).

    A dotless SSH host is an alias from ~/.ssh/config, so `resolve_host` is asked for the real one."""
    ssh = _SSH_URL.match(remote) or _SCP_REMOTE.match(remote)
    if ssh:
        host = ssh.groupdict().get("host") or ssh.group("bare")
        if "." not in host and resolve_host:
            host = resolve_host(host) or host
        return f"https://{host}/{ssh.group('path')}"
    http = _HTTP_REMOTE.match(remote)
    return f"https://{http.group(1)}" if http else None


@dataclass(frozen=True)
class Commit:
    hash: str
    subject: str
    author: str
    rel: str
    ts: int

    @classmethod
    def parse(cls, line: str) -> "Commit":
        short_hash, subject, author, rel, ts = line.split(FIELD_SEP)
        return cls(short_hash, subject, author, rel, int(ts))


@dataclass
class RepoStatus:
    name: str
    path: str
    branch: Optional[str] = None
    detached: bool = False
    default: Optional[str] = None
    upstream: Optional[str] = None
    ahead: int = 0
    behind: int = 0
    staged: int = 0
    unstaged: int = 0
    untracked: int = 0
    conflicts: int = 0
    stashes: int = 0
    commit: Optional[Commit] = None
    web: Optional[str] = None
    fetched_at: Optional[int] = None
    error: Optional[str] = None

    @property
    def tracked_changes(self) -> int:
        return self.staged + self.unstaged + self.conflicts

    @property
    def has_changes(self) -> bool:
        return self.tracked_changes + self.untracked > 0

    def to_dict(self) -> dict:
        data = asdict(self)
        data["fetchedAt"] = data.pop("fetched_at")
        return data


class PorcelainParser:
    """Fills a RepoStatus from `git status --porcelain=v2 --branch` output."""

    def __init__(self, status: RepoStatus):
        self.status = status

    def feed(self, text: str) -> RepoStatus:
        for line in text.splitlines():
            self._parse_line(line)
        return self.status

    def _parse_line(self, line: str):
        if line.startswith("# "):
            self._parse_header(line[2:])
        elif line[:2] in ("1 ", "2 "):
            self._count_change(line[2:4])
        elif line.startswith("u "):
            self.status.conflicts += 1
        elif line.startswith("? "):
            self.status.untracked += 1

    def _parse_header(self, header: str):
        key, _, value = header.partition(" ")
        if key == "branch.head":
            self.status.detached = value == "(detached)"
            self.status.branch = None if self.status.detached else value
        elif key == "branch.upstream":
            self.status.upstream = value
        elif key == "branch.ab":
            ahead, behind = value.split()
            self.status.ahead, self.status.behind = int(ahead[1:]), int(behind[1:])

    def _count_change(self, xy: str):
        self.status.staged += xy[0] != "."
        self.status.unstaged += xy[1] != "."


class Repository:
    FALLBACK_DEFAULTS = ("main", "master")

    def __init__(self, path: Path, name: str, git: Git):
        self.path = path
        self.name = name
        self.git = git

    def __repr__(self) -> str:
        return f"Repository({self.name!r})"

    def run(self, *args: str, raw: bool = False) -> GitResult:
        return self.git.run(self.path, *args, raw=raw)

    def status(self) -> RepoStatus:
        status = RepoStatus(name=self.name, path=str(self.path))
        result = self.run("status", "--porcelain=v2", "--branch")
        if not result.ok:
            status.error = result.err or f"git status failed ({result.code})"
            return status
        PorcelainParser(status).feed(result.out)
        self._add_details(status)
        return status

    def _add_details(self, status: RepoStatus):
        status.default = self.default_branch()
        status.commit = self.last_commit()
        status.stashes = self.stash_count()
        status.web = self.web_url()
        status.fetched_at = self.fetched_at()

    def default_branch(self) -> str:
        head = self.run("symbolic-ref", "--quiet", "--short", f"refs/remotes/{REMOTE}/HEAD")
        if head.ok and head.out.startswith(f"{REMOTE}/"):
            return head.out[len(REMOTE) + 1:]
        return next((b for b in self.FALLBACK_DEFAULTS if self.branch_exists(b)), "main")

    def current_branch(self) -> str:
        return self.run("branch", "--show-current").out

    def branch_exists(self, name: str) -> bool:
        return any(self.has_ref(ref) for ref in (LOCAL_PREFIX + name, REMOTE_PREFIX + name))

    def has_ref(self, ref: str) -> bool:
        return self.run("show-ref", "--verify", "--quiet", ref).ok

    def fast_forward_branch(self, name: str) -> GitResult:
        """Move local `name` up to origin/`name` without checking it out. Local only: no network.
        git refuses a non-fast-forward, and a branch checked out in this or another worktree."""
        return self.run("fetch", ".", f"{REMOTE_PREFIX}{name}:{LOCAL_PREFIX}{name}")

    def is_valid_branch_name(self, name: str) -> bool:
        return bool(name) and not name.startswith("-") and self.run("check-ref-format", "--branch", name).ok

    def last_commit(self) -> Optional[Commit]:
        result = self.run("log", "-1", f"--format={COMMIT_FORMAT}")
        return Commit.parse(result.out) if result.ok and result.out else None

    def stash_count(self) -> int:
        result = self.run("stash", "list")
        return len(result.out.splitlines()) if result.ok else 0

    def web_url(self) -> Optional[str]:
        result = self.run("remote", "get-url", REMOTE)
        return web_url(result.out, self.git.ssh_hostname) if result.ok else None

    def fetched_at(self) -> Optional[int]:
        fetch_head = self.git_dir() / "FETCH_HEAD"
        return int(fetch_head.stat().st_mtime) if fetch_head.exists() else None

    def git_dir(self) -> Path:
        """.git is usually a folder, but is a 'gitdir: <path>' file for worktrees and submodules."""
        dot_git = self.path / ".git"
        if dot_git.is_file():
            pointer = dot_git.read_text().strip()
            if pointer.startswith("gitdir:"):
                return (self.path / pointer[len("gitdir:"):].strip()).resolve()
        return dot_git

    def common_dir(self) -> Path:
        """Where refs, stashes and packed-refs live: the main repo's .git, even from a linked worktree."""
        git_dir = self.git_dir()
        try:
            return (git_dir / (git_dir / "commondir").read_text().strip()).resolve()
        except OSError:
            return git_dir

    def fingerprint(self) -> str:
        """A short value that changes when a commit, stage, stash, switch, fetch, pull or push happens here.
        Stats a few files under .git instead of running git, so it is cheap enough to poll."""
        git_dir, common = self.git_dir(), self.common_dir()
        paths = [git_dir / name for name in WORKTREE_STATE_FILES] + [common / name for name in SHARED_STATE_FILES]
        branch = self._checked_out_branch(git_dir)
        if branch:  # a push moves origin/<branch>, which changes the tile's ahead count
            paths.append(common / "logs" / f"{REMOTE_PREFIX}{branch}")
        stamps = "|".join(self._stamp(path) for path in paths)
        return hashlib.blake2b(stamps.encode(), digest_size=8).hexdigest()

    @staticmethod
    def _checked_out_branch(git_dir: Path) -> Optional[str]:
        try:
            head = (git_dir / "HEAD").read_text().strip()
        except OSError:
            return None
        return head[len("ref: " + LOCAL_PREFIX):] if head.startswith("ref: " + LOCAL_PREFIX) else None

    @staticmethod
    def _stamp(path: Path) -> str:
        try:
            stat = path.stat()
        except OSError:
            return "-"
        return f"{stat.st_mtime_ns}:{stat.st_size}"

    def branches(self) -> dict:
        result = self.run("for-each-ref", "--sort=-committerdate", f"--format={BRANCH_FORMAT}", "refs/heads", REMOTE_PREFIX)
        if not result.ok:
            raise RuntimeError(result.err)
        found: Dict[str, dict] = {}
        for line in result.out.splitlines():
            fields = line.split(FIELD_SEP)
            self._add_branch(found, *fields, *[""] * (BRANCH_FIELDS - len(fields)))  # output is stripped: \x1f counts as space
        return {"current": self.current_branch(), "branches": list(found.values())}

    def prunable_branches(self) -> dict:
        """Local branches that are safe to delete: merged into the default branch, or whose upstream was
        deleted on the remote ("gone", which is how squash- and rebase-merged branches look after a fetch).
        Never the default branch, the current branch, or one checked out in any worktree."""
        default = self.default_branch()
        result = self.run("for-each-ref", f"--format={PRUNE_FORMAT}", LOCAL_PREFIX)
        if not result.ok:
            raise RuntimeError(result.err)
        merged = set(self.run("branch", "--merged", default, "--format=%(refname)").out.splitlines())
        keep = {default, self.current_branch()}
        has_default = self.has_ref(LOCAL_PREFIX + default)
        branches = []
        for line in result.out.splitlines():
            ref, sha, track, worktree, rel, subject = line.split(FIELD_SEP, 5)
            name = ref[len(LOCAL_PREFIX):]
            reason = MERGED if ref in merged else GONE if track == "[gone]" else None
            if reason and name not in keep and not worktree:
                unmerged = self._count(f"{LOCAL_PREFIX}{default}..{sha}") if has_default and reason == GONE else 0
                branches.append({"name": name, "sha": sha, "reason": reason, "unmerged": unmerged,
                                 "rel": rel, "subject": subject})
        return {"default": default, "branches": branches, "fetchedAt": self.fetched_at()}

    def _count(self, revision_range: str) -> int:
        result = self.run("rev-list", "--count", revision_range)
        return int(result.out) if result.ok else 0

    @staticmethod
    def _add_branch(found: Dict[str, dict], ref: str, rel: str, sha: str, ts: str, upstream: str, track: str):
        """Newest first; a local branch replaces the remote one of the same name. Local branches also say how
        they compare with their upstream; `gone` means the upstream was deleted on the remote."""
        local = ref.startswith(LOCAL_PREFIX)
        name = ref[len(LOCAL_PREFIX if local else REMOTE_PREFIX):]
        if not local and (name == "HEAD" or name in found):
            return
        branch = {"name": name, "local": local, "rel": rel, "sha": sha, "ts": int(ts or 0)}
        if local:
            counts = dict((kind, int(n)) for kind, n in _TRACK_COUNT.findall(track))
            branch.update(upstream=upstream or None, ahead=counts.get("ahead", 0), behind=counts.get("behind", 0),
                          gone=track == "[gone]")
        found[name] = branch

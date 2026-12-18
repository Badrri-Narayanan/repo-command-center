"""Actions run on a repository from a tile or a bulk selection."""
from __future__ import annotations

import os
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .commands import Command, CommandRegistry, CommandRunner
from .explorer import Explorer, check_rev
from .gitcmd import GitResult
from .openers import Opener, OpenerRegistry
from .policy import SwitchPolicy
from .repository import GONE, LOCAL_PREFIX, REMOTE, REMOTE_PREFIX, Repository, RepoStatus

OK, SKIPPED, ERROR = "ok", "skipped", "error"
OPEN_PREFIX = "open_"
COMMAND_PREFIX = "cmd_"

Action = Callable[[Repository, dict], "OpResult"]


@dataclass
class OpResult:
    result: str
    message: str
    output: str = ""
    data: Optional[dict] = None

    @classmethod
    def ok(cls, message: str, output: str = "") -> "OpResult":
        return cls(OK, message, output)

    @classmethod
    def skipped(cls, message: str) -> "OpResult":
        return cls(SKIPPED, message)

    @classmethod
    def error(cls, message: str, output: str = "") -> "OpResult":
        return cls(ERROR, message, output)

    @classmethod
    def from_git(cls, result: GitResult, ok_message: str) -> "OpResult":
        if result.ok:
            return cls.ok(ok_message, result.output)
        return cls.error(result.error_line, result.output)

    @property
    def succeeded(self) -> bool:
        return self.result == OK

    def to_dict(self) -> dict:
        result = asdict(self)
        if self.data is None:
            del result["data"]
        return result


def launch_detached(cmd: List[str], cwd: Path):
    subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=os.name != "nt")


def _timestamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


class Operations:
    def __init__(self, policy: Optional[SwitchPolicy] = None, openers: Optional[OpenerRegistry] = None,
                 launcher: Callable[[List[str], Path], None] = launch_detached,
                 clock: Callable[[], str] = _timestamp, commands: Optional[CommandRegistry] = None,
                 command_runner: Optional[CommandRunner] = None):
        self.policy = policy or SwitchPolicy()
        self.openers = openers or OpenerRegistry()
        self.commands = commands or CommandRegistry()
        self._command_runner = command_runner or CommandRunner()
        self._launch = launcher
        self._clock = clock
        self._actions: Dict[str, Action] = {
            "fetch": self.fetch, "pull": self.pull, "switch_default": self.switch_default,
            "checkout": self.checkout, "sync": self.sync, "update_default": self.update_default, "stash": self.stash,
            "stash_pop": self.stash_pop, "stash_apply": self.stash_apply, "stash_drop": self.stash_drop,
            "prune": self.prune, "restore_branches": self.restore_branches,
        }

    def names(self) -> List[str]:
        return [*self._actions, *(OPEN_PREFIX + o.id for o in self.openers),
                *(COMMAND_PREFIX + c.id for c in self.commands)]

    def lookup(self, name) -> Action:
        if name in self._actions:
            return self._actions[name]
        opener = self._opener_for(name)
        if opener:
            return lambda repo, _body: self.open(repo, opener)
        command = self._command_for(name)
        if command:
            return lambda repo, _body: self.run_command(repo, command)
        raise ValueError(f"unknown op: {name}")

    def _opener_for(self, name) -> Optional[Opener]:
        if isinstance(name, str) and name.startswith(OPEN_PREFIX):
            return self.openers.get(name[len(OPEN_PREFIX):])
        return None

    def _command_for(self, name) -> Optional[Command]:
        if isinstance(name, str) and name.startswith(COMMAND_PREFIX):
            return self.commands.get(name[len(COMMAND_PREFIX):])
        return None

    def fetch(self, repo: Repository, _body: Optional[dict] = None) -> OpResult:
        return OpResult.from_git(repo.run("fetch", "--all", "--prune"), "fetched")

    def pull(self, repo: Repository, _body: Optional[dict] = None) -> OpResult:
        status = repo.status()
        blocker = self._pull_blocker(status)
        if blocker:
            return OpResult.skipped(blocker)
        before = repo.run("rev-parse", "HEAD").out
        result = repo.run("pull", "--ff-only")
        after = repo.run("rev-parse", "HEAD").out if result.ok else before
        if result.ok and after == before:  # git's wording is localized; HEAD is not
            return OpResult.ok("already up to date", result.out)
        pulled = OpResult.from_git(result, f"pulled {status.branch}")
        if pulled.succeeded:
            pulled.data = {"landed": {"between": f"{before}..{after}", "branch": status.branch}}
        return pulled

    @staticmethod
    def _pull_blocker(status: RepoStatus) -> Optional[str]:
        if status.detached:
            return "skipped: detached HEAD"
        if not status.upstream:
            return f"skipped: '{status.branch}' has no upstream"
        return None

    def switch_default(self, repo: Repository, _body: Optional[dict] = None) -> OpResult:
        return self.switch(repo, repo.default_branch())

    def switch(self, repo: Repository, target: str) -> OpResult:
        status = repo.status()
        if status.branch == target:
            return OpResult.ok(f"already on {target}")
        decision = self.policy.decide(repo, status)
        if not decision.proceed:
            return OpResult.skipped(decision.reason)
        return OpResult.from_git(repo.run("switch", target), f"switched to {target}")

    def checkout(self, repo: Repository, body: dict) -> OpResult:
        branch = self._requested_branch(body)
        if not repo.is_valid_branch_name(branch):
            return OpResult.error(f"invalid branch name: {branch!r}")
        if not repo.branch_exists(branch):
            return OpResult.skipped(f"skipped: no branch '{branch}'")
        return self.switch(repo, branch)

    @staticmethod
    def _requested_branch(body: dict) -> str:
        branch = str(body.get("branch", "")).strip()
        return branch[len("origin/"):] if branch.startswith("origin/") else branch

    def sync(self, repo: Repository, body: Optional[dict] = None) -> OpResult:
        """Morning sync: fetch, switch to the default branch, fast-forward pull. Stops at the first failure.
        When uncommitted work blocks the switch, the default branch is updated in place instead."""
        steps = [self.fetch(repo, body)]
        if steps[-1].succeeded:
            steps.append(self.switch_default(repo, body))
            if steps[-1].succeeded:
                steps.append(self.pull(repo, body))
            elif steps[-1].result == SKIPPED:
                steps.append(self._stay_and_update(repo, steps[-1]))
        return self._combine(steps)

    def _stay_and_update(self, repo: Repository, blocked: OpResult) -> OpResult:
        status = repo.status()
        updated = self._fast_forward_default(repo)
        if updated.result == SKIPPED:
            return blocked
        where = "detached HEAD" if status.detached else status.branch
        reason = blocked.message[len("skipped: "):] if blocked.message.startswith("skipped: ") else blocked.message
        return OpResult(updated.result, f"{updated.message}; stayed on {where} ({reason})", updated.output, updated.data)

    def update_default(self, repo: Repository, body: Optional[dict] = None) -> OpResult:
        """Bring the default branch up to date without leaving the current branch."""
        status = repo.status()
        if not status.detached and status.branch == repo.default_branch():
            return self.pull(repo, body)
        fetched = self.fetch(repo, body)
        if not fetched.succeeded:
            return fetched
        return self._combine([fetched, self._fast_forward_default(repo)])

    @staticmethod
    def _fast_forward_default(repo: Repository) -> OpResult:
        branch = repo.default_branch()
        local, remote = LOCAL_PREFIX + branch, REMOTE_PREFIX + branch
        if not repo.has_ref(local):
            return OpResult.skipped(f"skipped: no local '{branch}' branch")
        if not repo.has_ref(remote):
            return OpResult.skipped(f"skipped: no {REMOTE}/{branch}")
        behind = int(repo.run("rev-list", "--count", f"{local}..{remote}").out or 0)
        if not behind:
            return OpResult.ok(f"{branch} already up to date")
        if not repo.run("merge-base", "--is-ancestor", local, remote).ok:
            return OpResult.error(f"{branch} has diverged from {REMOTE}/{branch}")
        before, after = (repo.run("rev-parse", ref).out for ref in (local, remote))
        updated = OpResult.from_git(repo.fast_forward_branch(branch), f"{branch} updated: {behind} new commit(s)")
        if updated.succeeded:
            updated.data = {"landed": {"between": f"{before}..{after}", "branch": branch}}
        return updated

    @staticmethod
    def _combine(steps: List[OpResult]) -> OpResult:
        """The last step's result, message and data, with every step's output."""
        output = "\n".join(s.output for s in steps if s.output)
        return OpResult(steps[-1].result, steps[-1].message, output, steps[-1].data)

    def stash(self, repo: Repository, _body: Optional[dict] = None) -> OpResult:
        if not repo.status().has_changes:
            return OpResult.skipped("nothing to stash")
        message = f"rcc {self._clock()}"
        return OpResult.from_git(repo.run("stash", "push", "--include-untracked", "-m", message), "stashed")

    def stash_pop(self, repo: Repository, _body: Optional[dict] = None) -> OpResult:
        if not repo.stash_count():
            return OpResult.skipped("no stash entries")
        return OpResult.from_git(repo.run("stash", "pop"), "stash popped")

    def stash_apply(self, repo: Repository, body: dict) -> OpResult:
        """Apply one stash entry and keep it (unlike pop)."""
        ref = Explorer(repo).stash_ref(body.get("index"))
        return OpResult.from_git(repo.run("stash", "apply", ref), f"applied {ref}")

    def stash_drop(self, repo: Repository, body: dict) -> OpResult:
        ref = Explorer(repo).stash_ref(body.get("index"))
        return OpResult.from_git(repo.run("stash", "drop", ref), f"dropped {ref}")

    def prune(self, repo: Repository, body: dict) -> OpResult:
        """Delete the chosen branches, but only those that are still prunable now: the list is recomputed
        here, so a stale or hand-made request can never delete anything else."""
        chosen = self._requested_names(body)
        prunable = {b["name"]: b for b in repo.prunable_branches()["branches"]}
        victims = [prunable[name] for name in chosen if name in prunable]
        kept = [name for name in chosen if name not in prunable]
        if not victims:
            return OpResult.skipped("skipped: nothing to prune" + (f" ({', '.join(kept)} no longer prunable)" if kept else ""))
        results = {b["name"]: repo.run("branch", "-D" if b["reason"] == GONE else "-d", "--", b["name"]) for b in victims}
        deleted = [{"name": b["name"], "sha": b["sha"]} for b in victims if results[b["name"]].ok]
        failed = [name for name, r in results.items() if not r.ok]
        log = "\n".join(r.out or r.err for r in results.values())
        if not deleted:
            return OpResult.error(results[failed[0]].error_line, log)
        message = f"deleted {len(deleted)}: {', '.join(d['name'] for d in deleted)}"
        if failed:
            message += f"; could not delete {', '.join(failed)}"
        if kept:
            message += f"; kept {', '.join(kept)} (no longer prunable)"
        return OpResult(OK, message, log, {"deleted": deleted})

    @staticmethod
    def _requested_names(body: dict) -> List[str]:
        names = body.get("branches")
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ValueError("branches must be a list of names")
        return names

    def restore_branches(self, repo: Repository, body: dict) -> OpResult:
        """Undo for prune: recreate each branch at the commit it pointed to."""
        entries = body.get("branches")
        if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
            raise ValueError("branches must be a list of {name, sha}")
        restored: List[str] = []
        failed: List[str] = []
        outputs: List[str] = []
        pairs = [(str(e.get("name", "")), check_rev(str(e.get("sha", "")))) for e in entries]
        for name, _sha in pairs:
            if not repo.is_valid_branch_name(name):
                raise ValueError(f"invalid branch name: {name!r}")
        for name, sha in pairs:
            result = repo.run("branch", "--", name, sha)
            (restored if result.ok else failed).append(name)
            outputs.append(result.output)
        if not restored:
            return OpResult.error(f"could not restore {', '.join(failed)}", "\n".join(outputs))
        message = f"restored {len(restored)}: {', '.join(restored)}"
        if failed:
            message += f"; could not restore {', '.join(failed)}"
        return OpResult.ok(message, "\n".join(o for o in outputs if o))

    def open(self, repo: Repository, opener: Opener) -> OpResult:
        self._launch(opener.command_for(repo.path), repo.path)
        return OpResult.ok(f"opened in {opener.label}")

    def run_command(self, repo: Repository, command: Command) -> OpResult:
        done = self._command_runner.run(command, repo.path)
        took = f"{done.seconds:.0f}s"
        if done.timed_out:
            return OpResult.error(f"timed out after {command.timeout}s", done.output)
        if done.ok:
            return OpResult.ok(f"exit 0 after {took}", done.output)
        return OpResult.error(f"failed: exit {done.code} after {took}", done.output)

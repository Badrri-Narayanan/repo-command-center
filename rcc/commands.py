"""Your own commands (tests, builds, linters), defined in ~/.repo-command-center.json and run in a repo's folder:
    {"commands": [{"id": "test", "label": "Gradle test", "cmd": ["./gradlew", "test"], "timeout": 600}]}

Commands come only from that file. The browser can ask to run one by id, but can never define or change one.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

from .gitcmd import decode, to_lf
from .openers import default_config_file

ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
DEFAULT_TIMEOUT = 300
MAX_TIMEOUT = 3600
MAX_OUTPUT_CHARS = 100_000
TIMEOUT_EXIT_CODE = 124
NOT_STARTED_EXIT_CODE = 127


@dataclass(frozen=True)
class Command:
    id: str
    label: str
    cmd: tuple
    timeout: int = DEFAULT_TIMEOUT

    @classmethod
    def from_spec(cls, spec) -> "Command":
        if not isinstance(spec, dict):
            raise ValueError("each command must be an object")
        cid = spec.get("id")
        if not isinstance(cid, str) or not ID_PATTERN.fullmatch(cid):
            raise ValueError(f"invalid id {cid!r}: use letters, digits, - and _ (at most 40)")
        cmd = spec.get("cmd")
        if not isinstance(cmd, list) or not cmd or not all(isinstance(part, str) and part for part in cmd):
            raise ValueError(f"command {cid!r}: cmd must be a non-empty list of strings")
        label = spec.get("label", cid)
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"command {cid!r}: label must be text")
        timeout = spec.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= MAX_TIMEOUT:
            raise ValueError(f"command {cid!r}: timeout must be 1-{MAX_TIMEOUT} seconds")
        return cls(cid, label.strip(), tuple(cmd), timeout)

    def command_for(self, path: Path) -> List[str]:
        return [part.replace("{path}", str(path)) for part in self.cmd]

    def public(self) -> dict:
        return {"id": self.id, "label": self.label}


class CommandRegistry:
    def __init__(self, commands: Iterable[Command] = ()):
        self._by_id: Dict[str, Command] = {c.id: c for c in commands}

    def __iter__(self):
        return iter(self._by_id.values())

    def __len__(self) -> int:
        return len(self._by_id)

    def get(self, command_id: str) -> Optional[Command]:
        return self._by_id.get(command_id)

    def public(self) -> List[dict]:
        return [c.public() for c in self]

    @classmethod
    def load(cls, config_file: Optional[Path] = None, warn: Callable[[str], None] = print) -> "CommandRegistry":
        """A bad entry is skipped with a warning; the other commands still load."""
        config_file = config_file or default_config_file()
        try:
            specs = json.loads(config_file.read_text()).get("commands", [])
            if not isinstance(specs, list):
                raise TypeError("'commands' must be a list")
        except FileNotFoundError:
            return cls()
        except (ValueError, TypeError, AttributeError) as e:
            warn(f"warning: ignoring commands in {config_file}: {e}")
            return cls()
        commands: Dict[str, Command] = {}
        for spec in specs:
            try:
                command = Command.from_spec(spec)
            except ValueError as e:
                warn(f"warning: skipping a command in {config_file}: {e}")
                continue
            if command.id in commands:
                warn(f"warning: skipping a command in {config_file}: duplicate id {command.id!r}")
                continue
            commands[command.id] = command
        return cls(commands.values())


@dataclass(frozen=True)
class CommandResult:
    code: int
    output: str
    seconds: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


def kill_tree(process: subprocess.Popen, os_name: str = os.name, runner=subprocess.run):
    """Kill the command and everything it started: a build tool's child processes would otherwise keep running,
    and keep the output pipe open so the wait never ends."""
    if os_name == "nt":
        runner(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)


class CommandRunner:
    """Runs a command without a shell, in the repo's folder, with no input, a time limit and capped output."""

    def __init__(self, popen=subprocess.Popen, kill: Callable[[subprocess.Popen], None] = kill_tree,
                 clock: Callable[[], float] = time.monotonic, max_output: int = MAX_OUTPUT_CHARS):
        self._popen = popen
        self._kill = kill
        self._clock = clock
        self._max_output = max_output

    def run(self, command: Command, cwd: Path) -> CommandResult:
        started = self._clock()
        try:
            process = self._popen(command.command_for(cwd), cwd=str(cwd), stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        except OSError as e:
            return CommandResult(NOT_STARTED_EXIT_CODE, f"could not start {command.cmd[0]}: {e}", 0.0)
        timed_out = False
        try:
            out, _ = process.communicate(timeout=command.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._kill(process)
            out, _ = process.communicate()
        code = TIMEOUT_EXIT_CODE if timed_out else process.returncode
        return CommandResult(code, self._cap(to_lf(decode(out or b"")).rstrip()), self._clock() - started, timed_out)

    def _cap(self, text: str) -> str:
        """Keeps the end, where a failing test or build reports what went wrong."""
        if len(text) <= self._max_output:
            return text
        cut = len(text) - self._max_output
        return f"[first {cut} characters cut]\n{text[cut:]}"

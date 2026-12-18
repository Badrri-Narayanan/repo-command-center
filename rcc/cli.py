"""Command-line entry point: the dashboard server, plus headless commands for scripts and schedulers."""
from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import shutil
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Callable, List, Optional, TextIO

from . import __version__
from .bulk import BulkRunner, describe
from .commands import CommandRegistry
from .explorer import Explorer
from .filters import RepoFilter
from .mcp import McpServer
from .mcp_tools import RepoTools
from .openers import OpenerRegistry
from .operations import ERROR, Operations
from .report import digest_report, op_report, status_table, tally
from .repository import Repository
from .tickets import TicketSettings
from .web import App, NoFreePortError, make_server
from .workspace import Workspace

APP_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8765
STATUS_JOBS = 10
OP_JOBS = 6

OP_COMMANDS = {
    "fetch": ("fetch", "git fetch --all --prune"),
    "pull": ("pull", "git pull --ff-only on the current branch"),
    "sync": ("sync", "morning sync: fetch, switch to the default branch, pull --ff-only "
                     "(repos with uncommitted changes stay put and get their default branch updated)"),
    "switch-default": ("switch_default", "switch to each repo's default branch"),
    "update-default": ("update_default", "fast-forward each repo's default branch without switching to it"),
}
COMMANDS = ("serve", "status", "digest", *OP_COMMANDS, "mcp")
FILTER_FLAGS = (
    ("--behind", "behind", "behind their upstream"),
    ("--ahead", "ahead", "with unpushed commits"),
    ("--dirty", "dirty", "with uncommitted changes or untracked files"),
    ("--off-default", "offdefault", "not on their default branch"),
    ("--has-stash", "stash", "with stash entries"),
    ("--stale", "stale", "not fetched in the last 24 hours"),
    ("--errors", "error", "where git status failed"),
)


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _add_folder_args(parser: argparse.ArgumentParser):
    parser.add_argument("folder", nargs="?", help="folder containing repos (default: current directory)")
    parser.add_argument("--root", help=argparse.SUPPRESS)  # same as FOLDER, kept for compatibility
    parser.add_argument("--depth", type=int, default=1, choices=range(Workspace.MIN_DEPTH, Workspace.MAX_DEPTH + 1),
                        help="folder levels to search for repos, e.g. 2 for ~/code/<org>/<repo> (default 1)")


def _add_selection_args(parser: argparse.ArgumentParser):
    group = parser.add_argument_group("which repos (combined: a repo must match all of them)")
    for flag, key, help_text in FILTER_FLAGS:
        group.add_argument(flag, dest="filters", action="append_const", const=key, help=f"only repos {help_text}")
    group.add_argument("--name", default="", metavar="GLOB", help="only repos whose name matches, e.g. 'payments-*'")
    group.add_argument("--search", default="", metavar="TEXT", help="only repos whose name or current branch contains TEXT")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.set_defaults(filters=[])


def iso_date(text: str) -> str:
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD") from None


def last_workday(today: datetime.date) -> datetime.date:
    """Friday on a Monday or weekend, otherwise yesterday: what a standup looks back to."""
    days_back = {0: 3, 6: 2, 5: 1}.get(today.weekday(), 1)
    return today - datetime.timedelta(days=days_back)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rcc", description="Repo Command Center - manage all git repos in a folder",
        epilog="With no command it starts the dashboard: `rcc ~/code` is the same as `rcc serve ~/code`.")
    parser.add_argument("--version", action="version", version=f"rcc {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    serve = commands.add_parser("serve", help="start the dashboard in your browser (default)")
    _add_folder_args(serve)
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--no-browser", action="store_true")
    status = commands.add_parser("status", help="print the status of every repo")
    _add_folder_args(status)
    _add_selection_args(status)
    digest = commands.add_parser("digest", help="your own commits in every repo since the last workday, for a standup")
    _add_folder_args(digest)
    _add_selection_args(digest)
    digest.add_argument("--since", type=iso_date, metavar="YYYY-MM-DD",
                        help="start date (default: the last workday, i.e. Friday on a Monday)")
    for name, (_op, help_text) in OP_COMMANDS.items():
        command = commands.add_parser(name, help=help_text)
        _add_folder_args(command)
        _add_selection_args(command)
        command.add_argument("--jobs", type=positive_int, default=OP_JOBS, help=f"repos at a time (default {OP_JOBS})")
    mcp = commands.add_parser("mcp", help="serve the repos to an AI agent over MCP (stdio), read-only by default")
    _add_folder_args(mcp)
    mcp.add_argument("--allow-write", action="store_true", help="also offer the fetch, pull, sync and switch tools")
    return parser


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help", "--version")):
        argv = ["serve", *argv]
    return build_parser().parse_args(argv)


def resolve_root(args: argparse.Namespace) -> Path:
    root = Path(args.folder or args.root or os.getcwd()).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")
    if not shutil.which("git"):
        sys.exit("git was not found on PATH")
    return root


def build_app(root: Path, depth: int) -> App:
    openers = OpenerRegistry.detect()
    workspace = Workspace(root, depth, exclude=APP_DIR)
    return App(workspace, Operations(openers=openers, commands=CommandRegistry.load()), openers,
               tickets=TicketSettings.load())


def banner(app: App, url: str) -> str:
    tools = ", ".join(o.label for o in app.openers) or "none detected"
    ws = app.workspace
    return (f"Repo Command Center: {url}\n  folder: {ws.root} ({len(ws.discover())} repos, depth {ws.depth})"
            f"\n  open-in tools: {tools}{_commands_line(app)}\n  Ctrl+C to stop")


def _commands_line(app: App) -> str:
    labels = ", ".join(c.label for c in app.operations.commands)
    return f"\n  your commands: {labels}" if labels else ""


def serve(server):
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        server.server_close()


def serve_dashboard(args: argparse.Namespace, root: Path, server_factory, open_browser) -> int:
    app = build_app(root, args.depth)
    try:
        server, port = server_factory(app, args.port)
    except NoFreePortError:
        sys.exit("No free port found")
    url = f"http://127.0.0.1:{port}/"
    print(banner(app, url), flush=True)
    if not args.no_browser:
        threading.Timer(0.4, open_browser, (url,)).start()
    serve(server)
    return 0


def run_headless(args: argparse.Namespace, workspace: Workspace, out: TextIO, clock: Callable[[], float]) -> int:
    """Exit code 0 when every repo was ok or skipped, 1 when any failed."""
    selector = RepoFilter(args.filters, args.name, args.search)
    repos = [repo for repo in workspace.discover().values() if selector.matches_name(repo.name)]
    if args.command == "digest":
        return run_digest(args, workspace, _matching(repos, selector, clock), out, clock)
    if args.command == "status":
        statuses = [s for s in BulkRunner(STATUS_JOBS).statuses(repos) if selector.matches(s, clock())]
        if args.json:
            _write_json(out, {"root": str(workspace.root), "repos": [s.to_dict() for s in statuses]})
        else:
            out.write((status_table(statuses, clock()) if statuses else _nothing_matched(workspace)) + "\n")
        return 1 if any(s.error for s in statuses) else 0
    repos = _matching(repos, selector, clock)
    results = BulkRunner(args.jobs).run(Operations(), OP_COMMANDS[args.command][0], repos, {})
    outcomes = [(repo.name, result) for repo, result in zip(repos, results)]
    if args.json:
        _write_json(out, {"root": str(workspace.root), "command": args.command, "summary": tally(results),
                          "results": [{"repo": name, **result.to_dict()} for name, result in outcomes]})
    else:
        out.write((op_report(args.command, outcomes) if outcomes else _nothing_matched(workspace)) + "\n")
    return 1 if tally(results)[ERROR] else 0


def _matching(repos: List[Repository], selector: RepoFilter, clock: Callable[[], float]) -> List[Repository]:
    if not selector.needs_status:
        return repos
    matching = {s.name for s in BulkRunner(STATUS_JOBS).statuses(repos) if selector.matches(s, clock())}
    return [repo for repo in repos if repo.name in matching]


def run_digest(args: argparse.Namespace, workspace: Workspace, repos: List[Repository], out: TextIO,
               clock: Callable[[], float]) -> int:
    """Exit code 1 when any repo could not be read."""
    since = args.since or last_workday(datetime.date.fromtimestamp(clock())).isoformat()
    digests = BulkRunner(STATUS_JOBS).map(repos, lambda repo: Explorer(repo).digest(since),
                                          lambda repo, e: {"error": describe(e), "commits": []})
    rows = [(repo.name, digest) for repo, digest in zip(repos, digests)]
    if args.json:
        _write_json(out, {"root": str(workspace.root), "since": since,
                          "repos": [{"repo": name, **digest} for name, digest in rows]})
    else:
        out.write((digest_report(since, rows, clock()) if rows else _nothing_matched(workspace)) + "\n")
    return 1 if any("error" in digest for _, digest in rows) else 0


def _nothing_matched(workspace: Workspace) -> str:
    return f"No repos matched in {workspace.root} (depth {workspace.depth})."


def _write_json(out: TextIO, payload: dict):
    out.write(json.dumps(payload, indent=2) + "\n")


def serve_mcp(args: argparse.Namespace, workspace: Workspace, stdin: Optional[TextIO], out: TextIO, err: TextIO) -> int:
    """stdout belongs to the protocol, so the banner goes to stderr. Both directions are UTF-8 whatever the locale."""
    for stream in (out, err):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    lines = stdin if stdin is not None else io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    tools = RepoTools(workspace, allow_write=args.allow_write)
    mode = "read-write" if args.allow_write else "read-only"
    err.write(f"rcc mcp: {workspace.root} ({len(workspace.discover())} repos, depth {workspace.depth}), {mode}\n")
    err.flush()
    McpServer(tools).serve(lines, out, err)
    return 0


def main(argv: Optional[List[str]] = None, server_factory=make_server, open_browser=webbrowser.open,
         out: Optional[TextIO] = None, clock: Callable[[], float] = time.time,
         stdin: Optional[TextIO] = None, err: Optional[TextIO] = None) -> int:
    args = parse_args(argv)
    root = resolve_root(args)
    if args.command == "serve":
        return serve_dashboard(args, root, server_factory, open_browser)
    if args.command == "mcp":
        return serve_mcp(args, Workspace(root, args.depth, exclude=APP_DIR), stdin, out or sys.stdout, err or sys.stderr)
    if out is None:
        out = sys.stdout
        if hasattr(out, "reconfigure"):  # a branch name the console encoding can't show must not crash the run
            out.reconfigure(errors="replace")
    return run_headless(args, Workspace(root, args.depth, exclude=APP_DIR), out, clock)

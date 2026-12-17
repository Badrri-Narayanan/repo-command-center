"""Plain-text tables for the headless commands. ASCII only, so redirected output works on any console encoding."""
from __future__ import annotations

import datetime
from typing import Dict, Optional, Sequence, Tuple

from .operations import ERROR, OK, SKIPPED, OpResult
from .repository import RepoStatus

AGE_UNITS = ((86400 * 365, "y"), (86400 * 30, "mo"), (86400, "d"), (3600, "h"), (60, "m"))
STATUS_COLUMNS = ("REPO", "BRANCH", "BEHIND", "AHEAD", "CHANGED", "UNTRACKED", "STASH", "FETCHED", "NOTE")


def time_ago(epoch_seconds: Optional[int], now: float) -> str:
    """Same wording as the dashboard tiles (timeAgo in static/js/util.js)."""
    if not epoch_seconds:
        return "never"
    elapsed = now - epoch_seconds
    for seconds, unit in AGE_UNITS:
        if elapsed >= seconds:
            return f"{int(elapsed // seconds)}{unit} ago"
    return "just now"


def table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [max(len(str(row[i])) for row in [header, *rows]) for i in range(len(header))]
    lines = ["  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in [header, *rows]]
    return "\n".join(lines)


def count(value: int) -> str:
    return str(value) if value else ""


def notes(status: RepoStatus) -> str:
    if status.error:
        return f"error: {status.error.splitlines()[0]}"
    found = [
        "detached HEAD" if status.detached else "",
        "off default" if not status.detached and status.branch != status.default else "",
        "" if status.upstream or status.detached else "no upstream",
        f"{status.conflicts} conflict(s)" if status.conflicts else "",
    ]
    return ", ".join(note for note in found if note)


def status_table(statuses: Sequence[RepoStatus], now: float) -> str:
    rows = [(s.name, s.branch or "", count(s.behind), count(s.ahead), count(s.staged + s.unstaged + s.conflicts),
             count(s.untracked), count(s.stashes), "" if s.error else time_ago(s.fetched_at, now), notes(s))
            for s in statuses]
    return table(STATUS_COLUMNS, rows)


def tally(results: Sequence[OpResult]) -> Dict[str, int]:
    counts = {OK: 0, SKIPPED: 0, ERROR: 0}
    for result in results:
        counts[result.result] += 1
    return counts


def op_report(label: str, outcomes: Sequence[Tuple[str, OpResult]]) -> str:
    """One row per repo, git's output under each failure (that is what a cron log needs), then the totals."""
    lines = [table(("REPO", "RESULT", "MESSAGE"), [(name, r.result, r.message) for name, r in outcomes])]
    for name, result in outcomes:
        if result.result == ERROR and result.output:
            lines.append(f"\n{name}:\n" + "\n".join(f"  {line}" for line in result.output.splitlines()))
    counts = tally([r for _, r in outcomes])
    lines.append(f"\n{label}: {counts[OK]} ok, {counts[SKIPPED]} skipped, {counts[ERROR]} failed")
    return "\n".join(lines)


def digest_report(since: str, rows: Sequence[Tuple[str, dict]], now: float) -> str:
    """Your commits grouped by repo, newest first, then the repos with nothing to report."""
    weekday = datetime.date.fromisoformat(since).strftime("%a")
    lines = [f"Your commits since {weekday} {since}"]
    quiet, unset, failed = [], [], []
    for name, digest in rows:
        if "error" in digest:
            failed.append(f"{name} ({digest['error'].splitlines()[0]})")
        elif not digest.get("me"):
            unset.append(name)
        elif not digest["commits"]:
            quiet.append(name)
        else:
            more = "+" if digest.get("more") else ""
            lines.append(f"\n{name} ({len(digest['commits'])}{more})")
            lines.extend(f"  {c['short']}  {c['subject']}  [{c['branch']}]  {time_ago(c['ts'], now)}" for c in digest["commits"])
    total = sum(len(d["commits"]) for _, d in rows)
    lines.append(f"\n{total} commit(s) in {len(rows) - len(quiet) - len(unset) - len(failed)} repo(s).")
    for label, names in (("Nothing in", quiet), ("No git user.email set in", unset), ("Could not read", failed)):
        if names:
            lines.append(f"{label}: {', '.join(names)}")
    return "\n".join(lines)

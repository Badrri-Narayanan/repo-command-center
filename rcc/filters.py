"""Which repos a headless command acts on. Filter names match the dashboard's chips (FILTERS in static/js/model.js)."""
from __future__ import annotations

import fnmatch
from typing import Callable, Dict, Iterable

from .repository import RepoStatus

DAY_SECONDS = 86400

Test = Callable[[RepoStatus, float], bool]


def _loaded(status: RepoStatus) -> bool:
    return status.error is None


FILTERS: Dict[str, Test] = {
    "dirty": lambda s, now: _loaded(s) and s.has_changes,
    "behind": lambda s, now: _loaded(s) and s.behind > 0,
    "ahead": lambda s, now: _loaded(s) and s.ahead > 0,
    "offdefault": lambda s, now: _loaded(s) and s.branch != s.default,
    "stash": lambda s, now: _loaded(s) and s.stashes > 0,
    "stale": lambda s, now: _loaded(s) and (not s.fetched_at or now - s.fetched_at > DAY_SECONDS),
    "error": lambda s, now: not _loaded(s),
}


class RepoFilter:
    """Every given condition must hold: all named filters, the name glob, and the search text."""

    def __init__(self, names: Iterable[str] = (), name_glob: str = "", search: str = ""):
        self.names = list(dict.fromkeys(names))
        unknown = [n for n in self.names if n not in FILTERS]
        if unknown:
            raise ValueError(f"unknown filter: {', '.join(unknown)}")
        self.name_glob = name_glob.lower()
        self.search = search.lower()

    @property
    def needs_status(self) -> bool:
        """Name globs can be checked from the repo list alone; everything else needs `git status` first."""
        return bool(self.names or self.search)

    def matches_name(self, name: str) -> bool:
        return not self.name_glob or fnmatch.fnmatchcase(name.lower(), self.name_glob)

    def matches(self, status: RepoStatus, now: float) -> bool:
        return (self.matches_name(status.name) and self._matches_search(status)
                and all(FILTERS[name](status, now) for name in self.names))

    def _matches_search(self, status: RepoStatus) -> bool:
        """Like the dashboard's search box: the repo or its branch contains the text."""
        return not self.search or self.search in status.name.lower() or self.search in (status.branch or "").lower()

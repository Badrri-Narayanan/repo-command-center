"""Running one thing per repo across many repos, a few at a time, as the dashboard does in the browser."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Sequence, TypeVar

from .operations import Operations, OpResult
from .repository import Repository, RepoStatus

T = TypeVar("T")


class BulkRunner:
    """Results come back in the repos' order. A failure in one repo becomes that repo's result and never stops the rest."""

    def __init__(self, jobs: int = 6):
        if jobs < 1:
            raise ValueError("jobs must be at least 1")
        self.jobs = jobs

    def map(self, repos: Sequence[Repository], work: Callable[[Repository], T],
            on_error: Callable[[Repository, Exception], T]) -> List[T]:
        def guarded(repo: Repository) -> T:
            try:
                return work(repo)
            except Exception as e:  # one broken repo must not abort a run over dozens
                return on_error(repo, e)

        if not repos:
            return []
        with ThreadPoolExecutor(max_workers=min(self.jobs, len(repos))) as pool:
            return list(pool.map(guarded, repos))

    def statuses(self, repos: Sequence[Repository]) -> List[RepoStatus]:
        return self.map(repos, lambda repo: repo.status(),
                        lambda repo, e: RepoStatus(name=repo.name, path=str(repo.path), error=describe(e)))

    def run(self, operations: Operations, op: str, repos: Sequence[Repository], body: dict) -> List[OpResult]:
        action = operations.lookup(op)
        return self.map(repos, lambda repo: action(repo, body), lambda repo, e: OpResult.error(describe(e)))


def describe(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"

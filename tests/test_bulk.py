import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the app folder on sys.path)
from rcc.bulk import BulkRunner, describe
from rcc.operations import Operations, OpResult
from rcc.repository import Repository, RepoStatus


def repos(*names):
    return [Repository(Path(f"/code/{name}"), name, mock.Mock()) for name in names]


class TestBulkRunner(unittest.TestCase):
    def test_keeps_the_repos_order(self):
        def work(repo):
            time.sleep(0.03 if repo.name == "a" else 0)  # finishes last, still reported first
            return repo.name

        self.assertEqual(BulkRunner(3).map(repos("a", "b", "c"), work, lambda r, e: None), ["a", "b", "c"])

    def test_never_runs_more_than_jobs_at_once(self):
        lock, running, peak = threading.Lock(), [0], [0]

        def work(repo):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            time.sleep(0.02)
            with lock:
                running[0] -= 1

        BulkRunner(2).map(repos(*"abcdef"), work, lambda r, e: None)
        self.assertEqual(peak[0], 2)

    def test_one_failing_repo_does_not_stop_the_others(self):
        def work(repo):
            if repo.name == "b":
                raise OSError("disk gone")
            return repo.name

        results = BulkRunner(2).map(repos("a", "b", "c"), work, lambda repo, e: f"{repo.name} failed: {e}")
        self.assertEqual(results, ["a", "b failed: disk gone", "c"])

    def test_empty_input_and_invalid_jobs(self):
        self.assertEqual(BulkRunner().map([], lambda r: 1, lambda r, e: 0), [])
        with self.assertRaises(ValueError):
            BulkRunner(0)

    def test_statuses_turn_exceptions_into_error_statuses(self):
        good, bad = repos("good", "bad")
        good.status = lambda: RepoStatus(name="good", path="/code/good")
        bad.status = mock.Mock(side_effect=PermissionError("denied"))
        result = BulkRunner().statuses([good, bad])
        self.assertIsNone(result[0].error)
        self.assertEqual((result[1].name, result[1].error), ("bad", "PermissionError: denied"))

    def test_run_passes_the_body_and_turns_exceptions_into_errors(self):
        ops = Operations()
        calls = []

        def fetch(repo, body):
            calls.append((repo.name, body))
            if repo.name == "bad":
                raise RuntimeError("boom")
            return OpResult.ok("fetched")

        ops._actions["fetch"] = fetch
        results = BulkRunner().run(ops, "fetch", repos("good", "bad"), {"x": 1})
        self.assertEqual([(r.result, r.message) for r in results], [("ok", "fetched"), ("error", "RuntimeError: boom")])
        self.assertEqual(sorted(calls), [("bad", {"x": 1}), ("good", {"x": 1})])

    def test_unknown_operation_fails_before_touching_any_repo(self):
        with self.assertRaisesRegex(ValueError, "unknown op"):
            BulkRunner().run(Operations(), "nope", repos("a"), {})

    def test_describe(self):
        self.assertEqual(describe(KeyError("x")), "KeyError: 'x'")


if __name__ == "__main__":
    unittest.main()

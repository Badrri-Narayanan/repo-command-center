import unittest

import helpers  # noqa: F401  (puts the app folder on sys.path)
from rcc.operations import OpResult
from rcc.report import STATUS_COLUMNS, notes, op_report, status_table, table, tally, time_ago
from rcc.repository import RepoStatus

NOW = 1_800_000_000


def status(name="api", **fields) -> RepoStatus:
    base = dict(branch="main", default="main", upstream="origin/main", fetched_at=NOW - 7200)
    return RepoStatus(name=name, path=f"/code/{name}", **{**base, **fields})


class TestTimeAgo(unittest.TestCase):
    def test_units_match_the_dashboard(self):
        cases = {None: "never", NOW - 30: "just now", NOW - 90: "1m ago", NOW - 7200: "2h ago",
                 NOW - 86400 * 3: "3d ago", NOW - 86400 * 61: "2mo ago", NOW - 86400 * 400: "1y ago"}
        for when, expected in cases.items():
            with self.subTest(when=when):
                self.assertEqual(time_ago(when, NOW), expected)


class TestStatusTable(unittest.TestCase):
    def test_columns_line_up_and_zeroes_are_blank(self):
        web = status("long-name-web", staged=1, unstaged=1, untracked=2, stashes=1)
        text = status_table([status("api", behind=3), web], NOW)
        header, first, second = text.splitlines()
        self.assertEqual(tuple(header.split()), STATUS_COLUMNS)
        self.assertEqual(first.split(), ["api", "main", "3", "2h", "ago"])
        self.assertEqual(second.split(), ["long-name-web", "main", "2", "2", "1", "2h", "ago"])
        self.assertEqual(header.index("BEHIND"), first.index("3"))
        self.assertTrue(text.isascii())

    def test_notes(self):
        self.assertEqual(notes(status()), "")
        self.assertEqual(notes(status(branch="feat/x", upstream=None)), "off default, no upstream")
        self.assertEqual(notes(status(branch=None, detached=True, upstream=None)), "detached HEAD")
        self.assertEqual(notes(status(conflicts=2)), "2 conflict(s)")
        self.assertEqual(notes(status(error="fatal: not a git repository\nmore")), "error: fatal: not a git repository")

    def test_a_failed_status_has_no_fetch_age(self):
        line = status_table([status(error="boom", fetched_at=None)], NOW).splitlines()[1]
        self.assertNotIn("never", line)
        self.assertTrue(line.endswith("error: boom"))

    def test_table_trims_trailing_spaces(self):
        self.assertEqual(table(("A", "B"), [("long", "")]), "A     B\nlong")


class TestOpReport(unittest.TestCase):
    def test_rows_failure_output_and_totals(self):
        outcomes = [("api", OpResult.ok("pulled main", "Updating a..b")),
                    ("web", OpResult.skipped("skipped: detached HEAD")),
                    ("db", OpResult.error("fatal: could not read", "fatal: could not read\nfrom remote"))]
        text = op_report("pull", outcomes)
        self.assertIn("api   ok       pulled main", text)
        self.assertIn("db:\n  fatal: could not read\n  from remote", text)
        self.assertNotIn("Updating", text)  # output is shown for failures only
        self.assertTrue(text.endswith("pull: 1 ok, 1 skipped, 1 failed"))

    def test_tally(self):
        self.assertEqual(tally([OpResult.ok("x"), OpResult.ok("y"), OpResult.error("z")]), {"ok": 2, "skipped": 0, "error": 1})


if __name__ == "__main__":
    unittest.main()

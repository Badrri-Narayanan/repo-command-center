import re
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the app folder on sys.path)
from rcc.filters import DAY_SECONDS, FILTERS, RepoFilter
from rcc.repository import RepoStatus

NOW = 1_800_000_000
MODEL_JS = Path(__file__).resolve().parent.parent / "rcc" / "ui" / "static" / "js" / "model.js"
UI_ONLY_FILTERS = {"all", "selected", "pinned"}


def status(name="api", **fields) -> RepoStatus:
    base = dict(branch="main", default="main", upstream="origin/main", fetched_at=NOW - 60)
    return RepoStatus(name=name, path=f"/code/{name}", **{**base, **fields})


class TestFilters(unittest.TestCase):
    def test_each_filter(self):
        cases = {
            "dirty": (status(untracked=1), status(staged=1), status()),
            "behind": (status(behind=2), status(behind=1), status(ahead=3)),
            "ahead": (status(ahead=1), status(ahead=5), status(behind=1)),
            "offdefault": (status(branch="feat/x"), status(branch=None, detached=True), status()),
            "stash": (status(stashes=1), status(stashes=2), status()),
            "stale": (status(fetched_at=None), status(fetched_at=NOW - DAY_SECONDS - 1), status(fetched_at=NOW - 10)),
            "error": (status(error="boom"), status(error="fatal"), status()),
        }
        for name, (yes, also_yes, no) in cases.items():
            with self.subTest(filter=name):
                test = FILTERS[name]
                self.assertEqual((test(yes, NOW), test(also_yes, NOW), test(no, NOW)), (True, True, False))

    def test_a_repo_whose_status_failed_only_matches_errors(self):
        broken = status(error="boom", behind=3, untracked=2, fetched_at=None)
        self.assertEqual([name for name, test in FILTERS.items() if test(broken, NOW)], ["error"])

    def test_names_match_the_dashboard_chips(self):
        source = MODEL_JS.read_text(encoding="utf-8")
        block = source[source.index("export const FILTERS = {"):]
        block = block[:block.index("\n};")]
        js_names = set(re.findall(r"^\s{2}(\w+): \{", block, re.MULTILINE))
        self.assertEqual(set(FILTERS), js_names - UI_ONLY_FILTERS)


class TestRepoFilter(unittest.TestCase):
    def test_everything_must_match(self):
        selector = RepoFilter(["behind", "dirty"])
        self.assertTrue(selector.matches(status(behind=1, unstaged=1), NOW))
        self.assertFalse(selector.matches(status(behind=1), NOW))

    def test_name_glob_is_case_insensitive_and_checked_without_status(self):
        selector = RepoFilter(name_glob="Payments-*")
        self.assertFalse(selector.needs_status)
        self.assertTrue(selector.matches_name("payments-api"))
        self.assertFalse(selector.matches_name("org/payments-api"))
        self.assertTrue(RepoFilter(name_glob="*/payments-*").matches_name("org/payments-api"))
        self.assertTrue(RepoFilter().matches_name("anything"))

    def test_search_matches_repo_or_branch_like_the_dashboard(self):
        selector = RepoFilter(search="off-1234")
        self.assertTrue(selector.needs_status)
        self.assertTrue(selector.matches(status(branch="feat/OFF-1234-login"), NOW))
        self.assertTrue(selector.matches(status(name="off-1234-spike"), NOW))
        self.assertFalse(selector.matches(status(branch=None, detached=True), NOW))

    def test_rejects_unknown_filters_and_ignores_repeats(self):
        with self.assertRaisesRegex(ValueError, "unknown filter: nope"):
            RepoFilter(["behind", "nope"])
        self.assertEqual(RepoFilter(["behind", "behind"]).names, ["behind"])


if __name__ == "__main__":
    unittest.main()

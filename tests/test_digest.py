"""The standup digest: your own commits since a date, and what a pull brought in."""
import datetime
import io
import json
import os
import subprocess
import unittest
from unittest import mock

from helpers import GitTestCase, git
from rcc import cli
from rcc.explorer import BETWEEN, Explorer, check_between, check_date
from rcc.operations import Operations
from rcc.report import digest_report

ME = "test@example.com"


def commit_at(repo, message, when, email=ME):
    env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_EMAIL=email)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", message], check=True, env=env)


class TestValidation(unittest.TestCase):
    def test_dates_become_midnight(self):
        self.assertEqual(check_date("2030-01-16"), "2030-01-16 00:00")
        for bad in ("", None, "yesterday", "2026-1-5", "2026-13-01", "2026-02-30", "2030-01-16 08:00", "--all"):
            with self.subTest(date=bad), self.assertRaises(ValueError):
                check_date(bad)

    def test_between_takes_two_hashes(self):
        self.assertEqual(check_between("abcd..0123456789"), "abcd..0123456789")
        for bad in ("", None, "abcd", "abcd...ef01", "HEAD..abcd", "--all..abcd", "abcd..main", "abcd..ef01..aa11"):
            with self.subTest(range=bad), self.assertRaises(ValueError):
                check_between(bad)


class TestDigest(GitTestCase):
    def setUp(self):
        super().setUp()
        self.path = self.fx.remote_repo("svc")
        git(self.path, "config", "user.email", ME)
        self.ex = Explorer(self.repository(self.path))

    def subjects(self, since="2030-01-16"):
        return [(c["subject"], c["branch"]) for c in self.ex.digest(since)["commits"]]

    def test_own_commits_on_any_branch_since_midnight(self):
        commit_at(self.path, "before", "2030-01-15T23:59:00")
        commit_at(self.path, "early", "2030-01-16T00:01:00")
        commit_at(self.path, "someone else", "2030-01-16T09:00:00", email="other@example.com")
        git(self.path, "switch", "-q", "-c", "feat/OFF-1")
        commit_at(self.path, "on a branch", "2030-01-16T10:00:00")
        git(self.path, "push", "-q", "-u", "origin", "feat/OFF-1")
        git(self.path, "switch", "-q", "main")
        git(self.path, "merge", "-q", "--no-ff", "-m", "merge it", "feat/OFF-1")
        self.assertEqual([subject for subject, _ in self.subjects()], ["on a branch", "early"])
        self.assertEqual(self.subjects()[0][1], "feat/OFF-1")
        self.assertEqual(self.ex.digest("2030-01-16")["me"], ME)

    def test_leaves_out_stash_entries_and_remote_branches_are_named(self):
        (self.path / "README.md").write_text("wip\n")
        git(self.path, "stash", "-q")
        git(self.path, "switch", "-q", "-c", "gone-local")
        commit_at(self.path, "pushed only", "2030-01-16T11:00:00")
        git(self.path, "push", "-q", "origin", "gone-local:feat/remote")
        git(self.path, "switch", "-q", "main")
        git(self.path, "branch", "-q", "-D", "gone-local")
        self.assertEqual(self.subjects(), [("pushed only", "origin/feat/remote")])

    def test_caps_the_list(self):
        for i in range(3):
            commit_at(self.path, f"c{i}", "2030-01-16T12:00:00")
        with mock.patch.object(Explorer, "MAX_PAGE_SIZE", 2):
            digest = self.ex.digest("2030-01-16")
        self.assertEqual((len(digest["commits"]), digest["more"]), (2, True))

    def test_without_an_email_or_commits(self):
        git(self.path, "config", "--unset", "user.email")
        self.assertEqual(self.ex.digest("2030-01-16")["note"], "no git user.email set for this repo")
        empty = self.fx.root / "empty"
        git(self.fx.root, "init", "-q", str(empty))
        git(empty, "config", "user.email", ME)
        self.assertEqual(Explorer(self.repository(empty)).digest("2030-01-16")["commits"], [])

    def test_a_failed_log_raises(self):
        plain = self.fx.root / "plain"
        plain.mkdir()
        with mock.patch.object(Explorer, "my_email", return_value=ME), self.assertRaises(RuntimeError):
            Explorer(self.repository(plain)).digest("2030-01-16")

    def test_log_between_two_commits(self):
        before = git(self.path, "rev-parse", "HEAD")
        for i in range(2):
            self.fx.commit(self.path, f"new {i}")
        after = git(self.path, "rev-parse", "HEAD")
        log = self.ex.log(BETWEEN, between=f"{before}..{after}")
        self.assertEqual([c["subject"] for c in log["commits"]], ["new 1", "new 0"])
        with self.assertRaises(ValueError):
            self.ex.log(BETWEEN, between="HEAD~2..HEAD")


class TestLandedRange(GitTestCase):
    def setUp(self):
        super().setUp()
        self.path = self.fx.remote_repo("svc")
        self.repo = self.repository(self.path)
        self.ops = Operations()

    def landed(self, result):
        return result.data["landed"]

    def test_pull_reports_the_range_it_brought_in(self):
        before = git(self.path, "rev-parse", "HEAD")
        self.fx.push_upstream("svc", 2)
        result = self.ops.pull(self.repo)
        after = git(self.path, "rev-parse", "HEAD")
        self.assertEqual(self.landed(result), {"between": f"{before}..{after}", "branch": "main"})
        self.assertIsNone(self.ops.pull(self.repo).data)

    def test_sync_reports_it_from_a_clean_or_a_dirty_repo(self):
        self.fx.push_upstream("svc")
        git(self.path, "switch", "-q", "-c", "feat")
        self.assertEqual(self.landed(self.ops.sync(self.repo))["branch"], "main")
        self.fx.push_upstream("svc")
        git(self.path, "switch", "-q", "feat")
        (self.path / "README.md").write_text("dirty\n")
        before = git(self.path, "rev-parse", "main")
        result = self.ops.sync(self.repo)
        self.assertIn("stayed on feat", result.message)
        self.assertEqual(self.landed(result), {"between": f"{before}..{git(self.path, 'rev-parse', 'main')}", "branch": "main"})

    def test_update_default_reports_it(self):
        self.fx.push_upstream("svc")
        git(self.path, "switch", "-q", "-c", "feat")
        self.assertEqual(self.landed(self.ops.update_default(self.repo))["branch"], "main")


class TestDigestCommand(GitTestCase):
    def setUp(self):
        super().setUp()
        self.api = self.fx.remote_repo("api")
        self.web = self.fx.remote_repo("web")
        for repo in (self.api, self.web):
            git(repo, "config", "user.email", ME)
        commit_at(self.api, "Add login", "2030-01-16T10:00:00")
        self.thursday = datetime.datetime(2030, 1, 17, 12).timestamp()

    def run_cli(self, *argv):
        out = io.StringIO()
        code = cli.main(["digest", str(self.fx.root), *argv], out=out, clock=lambda: self.thursday)
        return code, out.getvalue()

    def test_text_defaults_to_the_last_workday(self):
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Your commits since Wed 2030-01-16\n\napi (1)\n"))
        self.assertIn("Add login  [main]", out)
        self.assertIn("Nothing in: web", out)

    def test_json_with_a_date_and_a_name_filter(self):
        code, out = self.run_cli("--since", "2030-01-17", "--json", "--name", "a*")
        data = json.loads(out)
        self.assertEqual((code, data["since"], [r["repo"] for r in data["repos"]]), (0, "2030-01-17", ["api"]))
        self.assertEqual(data["repos"][0]["commits"], [])

    def test_a_repo_that_cannot_be_read_exits_1(self):
        with mock.patch.object(Explorer, "digest", side_effect=RuntimeError("boom")):
            code, out = self.run_cli("--behind")
        self.assertEqual(code, 0)
        self.assertIn("No repos matched", out)
        with mock.patch.object(Explorer, "digest", side_effect=RuntimeError("boom")):
            code, out = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("Could not read: api (RuntimeError: boom), web (RuntimeError: boom)", out)

    def test_bad_date_is_refused(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.run_cli("--since", "monday")


class TestLastWorkday(unittest.TestCase):
    def test_looks_back_over_weekends(self):
        days = {"Mon": (2026, 12, 14), "Tue": (2026, 12, 15), "Sat": (2026, 12, 19), "Sun": (2026, 12, 20)}
        expected = {"Mon": 11, "Tue": 14, "Sat": 18, "Sun": 18}
        for day, ymd in days.items():
            with self.subTest(day=day):
                self.assertEqual(cli.last_workday(datetime.date(*ymd)), datetime.date(2026, 12, expected[day]))


class TestDigestReport(unittest.TestCase):
    def test_groups_commits_and_lists_the_rest(self):
        commit = {"short": "abc1234", "subject": "Fix it", "branch": "feat/X-1", "ts": 1_800_000_000 - 3600}
        rows = [("api", {"me": ME, "commits": [commit], "more": True}), ("docs", {"me": ME, "commits": []}),
                ("old", {"me": None, "commits": []}), ("bad", {"error": "RuntimeError: x\nmore", "commits": []})]
        self.assertEqual(digest_report("2026-12-14", rows, 1_800_000_000), "\n".join([
            "Your commits since Mon 2026-12-14", "", "api (1+)", "  abc1234  Fix it  [feat/X-1]  1h ago", "",
            "1 commit(s) in 1 repo(s).", "Nothing in: docs", "No git user.email set in: old",
            "Could not read: bad (RuntimeError: x)"]))

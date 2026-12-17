import subprocess
import unittest
from pathlib import Path
from unittest import mock

from helpers import GitTestCase, git
from rcc.gitcmd import Git, GitResult
from rcc.openers import Opener, OpenerRegistry
from rcc.operations import Operations, OpResult, launch_detached
from rcc.policy import Decision, SwitchPolicy
from rcc.repository import Repository, RepoStatus


class TestOpResult(unittest.TestCase):
    def test_from_git(self):
        self.assertEqual(OpResult.from_git(GitResult(0, "out", "err"), "done"), OpResult("ok", "done", "out\nerr"))
        self.assertEqual(OpResult.from_git(GitResult(1, "", "fatal: x\ny"), "done"), OpResult("error", "fatal: x", "fatal: x\ny"))

    def test_constructors_and_dict(self):
        self.assertTrue(OpResult.ok("m").succeeded)
        self.assertFalse(OpResult.skipped("m").succeeded)
        self.assertEqual(OpResult.error("m").to_dict(), {"result": "error", "message": "m", "output": ""})
        self.assertEqual(OpResult("ok", "m", data={"x": 1}).to_dict()["data"], {"x": 1})


class TestSwitchPolicy(unittest.TestCase):
    def test_tracked_changes_block_untracked_do_not(self):
        policy = SwitchPolicy()
        self.assertEqual(policy.decide(None, RepoStatus("r", "/r", untracked=3)), Decision(True))
        decision = policy.decide(None, RepoStatus("r", "/r", staged=1, unstaged=2))
        self.assertFalse(decision.proceed)
        self.assertIn("3 uncommitted", decision.reason)


def translated_pull_runner(text):
    """Real git, except that `pull` reports `text` instead of git's own (English) wording."""
    def run(cmd, **kwargs):
        done = subprocess.run(cmd, **kwargs)
        if "pull" in cmd:
            done.stdout = text.encode()
        return done
    return run


class OperationsTestCase(GitTestCase):
    def setUp(self):
        super().setUp()
        self.launched = []
        opener = Opener("tool", "Tool", "T", "editor", ("tool", "--dir={path}"))
        self.ops = Operations(openers=OpenerRegistry([opener]),
                              launcher=lambda cmd, cwd: self.launched.append((cmd, cwd)),
                              clock=lambda: "2026-01-01 09:00")
        self.path = self.fx.remote_repo("svc")
        self.repo = self.repository(self.path)

    def branch(self):
        return git(self.path, "branch", "--show-current")


class TestLookup(OperationsTestCase):
    def test_names_include_openers(self):
        self.assertIn("sync", self.ops.names())
        self.assertIn("open_tool", self.ops.names())

    def test_default_clock_is_a_readable_timestamp(self):
        self.assertRegex(Operations()._clock(), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_unknown_operation(self):
        for name in ("rm -rf", "open_missing", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.ops.lookup(name)

    def test_open_launches_with_substituted_path(self):
        result = self.ops.lookup("open_tool")(self.repo, {})
        self.assertEqual(result.message, "opened in Tool")
        self.assertEqual(self.launched, [(["tool", f"--dir={self.path}"], self.path)])

    def test_launch_detached_uses_popen(self):
        with mock.patch("rcc.operations.subprocess.Popen") as popen:
            launch_detached(["tool"], Path("/somewhere"))
        self.assertEqual(popen.call_args.kwargs["cwd"], str(Path("/somewhere")))


class TestFetchAndPull(OperationsTestCase):
    def test_fetch(self):
        self.fx.push_upstream("svc")
        self.assertTrue(self.ops.fetch(self.repo).succeeded)
        self.assertEqual(self.repo.status().behind, 1)

    def test_pull_fast_forwards(self):
        self.fx.push_upstream("svc", 2)
        result = self.ops.pull(self.repo)
        self.assertEqual((result.result, result.message), ("ok", "pulled main"))
        self.assertEqual(self.repo.status().behind, 0)

    def test_pull_when_already_up_to_date(self):
        self.assertEqual(self.ops.pull(self.repo).message, "already up to date")

    def test_pull_decision_does_not_depend_on_git_wording(self):
        french = Operations(clock=lambda: "now")
        repo = Repository(self.path, "svc", Git(runner=translated_pull_runner("Déjà à jour.")))
        self.assertEqual(french.pull(repo).message, "already up to date")
        self.fx.push_upstream("svc")
        self.assertEqual(french.pull(repo).message, "pulled main")

    def test_pull_skips_detached_and_untracked_branches(self):
        git(self.path, "checkout", "-q", "-b", "no-upstream")
        self.assertIn("no upstream", self.ops.pull(self.repo).message)
        git(self.path, "checkout", "-q", "--detach")
        self.assertIn("detached", self.ops.pull(self.repo).message)

    def test_pull_refuses_to_merge_diverged_branch(self):
        self.fx.push_upstream("svc")
        self.fx.commit(self.path, "local work", "local.txt")
        self.assertEqual(self.ops.pull(self.repo).result, "error")


class TestSwitching(OperationsTestCase):
    def test_switch_default_from_feature_branch(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        self.assertEqual(self.ops.switch_default(self.repo).message, "switched to main")
        self.assertEqual(self.branch(), "main")

    def test_already_on_target(self):
        self.assertEqual(self.ops.switch_default(self.repo).message, "already on main")

    def test_dirty_repo_is_skipped(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        (self.path / "README.md").write_text("wip")
        self.assertEqual(self.ops.switch_default(self.repo).result, "skipped")
        self.assertEqual(self.branch(), "feat")

    def test_custom_policy_is_used(self):
        class Never(SwitchPolicy):
            def decide(self, repo, status):
                return Decision(False, "frozen")

        git(self.path, "checkout", "-q", "-b", "feat")
        self.assertEqual(Operations(policy=Never()).switch_default(self.repo).message, "frozen")

    def test_git_failure_is_reported(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        real_run = self.repo.run

        def failing_switch(*args):
            return GitResult(1, "", "fatal: nope") if args[0] == "switch" else real_run(*args)

        with mock.patch.object(self.repo, "run", side_effect=failing_switch):
            result = self.ops.switch(self.repo, "main")
        self.assertEqual((result.result, result.message), ("error", "fatal: nope"))

    def test_checkout_validation(self):
        self.assertEqual(self.ops.checkout(self.repo, {"branch": "-rf"}).result, "error")
        self.assertEqual(self.ops.checkout(self.repo, {"branch": "nope"}).result, "skipped")

    def test_checkout_remote_only_branch_creates_tracking_branch(self):
        self.fx.push_branch("svc", "feature/x")
        git(self.path, "fetch", "-q")
        self.assertTrue(self.ops.checkout(self.repo, {"branch": "origin/feature/x"}).succeeded)
        status = self.repo.status()
        self.assertEqual((status.branch, status.upstream), ("feature/x", "origin/feature/x"))


class TestSync(OperationsTestCase):
    def test_switches_and_pulls(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        self.fx.push_upstream("svc", 3)
        self.assertEqual(self.ops.sync(self.repo).message, "pulled main")
        status = self.repo.status()
        self.assertEqual((status.branch, status.behind), ("main", 0))

    def test_dirty_repo_stays_put_and_gets_its_default_branch_updated(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        (self.path / "README.md").write_text("wip")
        self.fx.push_upstream("svc", 3)
        result = self.ops.sync(self.repo)
        self.assertEqual((result.result, result.message),
                         ("ok", "main updated: 3 new commit(s); stayed on feat (1 uncommitted change(s))"))
        self.assertEqual(self.branch(), "feat")
        self.assertEqual((self.path / "README.md").read_text(), "wip")
        self.assertEqual(git(self.path, "rev-parse", "main"), git(self.path, "rev-parse", "origin/main"))

    def test_dirty_detached_head_and_custom_policy_reason(self):
        class Never(SwitchPolicy):
            def decide(self, repo, status):
                return Decision(False, "frozen")

        git(self.path, "checkout", "-q", "--detach")
        self.fx.push_upstream("svc")
        result = Operations(policy=Never()).sync(self.repo)
        self.assertEqual(result.message, "main updated: 1 new commit(s); stayed on detached HEAD (frozen)")

    def test_keeps_the_skip_when_there_is_nothing_to_update(self):
        solo = self.fx.local_repo("solo")
        git(solo, "checkout", "-q", "-b", "feat")
        self.fx.commit(solo, "tracked", "a.txt")
        (solo / "a.txt").write_text("wip")
        result = self.ops.sync(self.repository(solo))
        self.assertEqual((result.result, result.message), ("skipped", "skipped: 1 uncommitted change(s)"))

    def test_reports_a_diverged_default_branch(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        (self.path / "README.md").write_text("wip")
        self.fx.commit(self.path, "on main", "main.txt")
        git(self.path, "branch", "-f", "main", "HEAD")
        self.fx.push_upstream("svc")
        result = self.ops.sync(self.repo)
        self.assertEqual(result.result, "error")
        self.assertTrue(result.message.startswith("main has diverged from origin/main; stayed on feat"))

    def test_stops_when_fetch_fails(self):
        git(self.path, "remote", "set-url", "origin", str(self.fx.base / "missing.git"))
        self.assertEqual(self.ops.sync(self.repo).result, "error")

    def test_stops_when_the_switch_fails(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        real_run = self.repo.run
        calls = []

        def failing_switch(*args):
            calls.append(args[0])
            return GitResult(1, "", "fatal: nope") if args[0] == "switch" else real_run(*args)

        with mock.patch.object(self.repo, "run", side_effect=failing_switch):
            result = self.ops.sync(self.repo)
        self.assertEqual((result.result, result.message), ("error", "fatal: nope"))
        self.assertNotIn("pull", calls)


class TestUpdateDefault(OperationsTestCase):
    def on_feature_branch(self):
        git(self.path, "checkout", "-q", "-b", "feat")
        (self.path / "README.md").write_text("wip")

    def test_fast_forwards_the_default_branch_without_switching(self):
        self.on_feature_branch()
        self.fx.push_upstream("svc", 2)
        result = self.ops.update_default(self.repo)
        self.assertEqual((result.result, result.message), ("ok", "main updated: 2 new commit(s)"))
        self.assertEqual(self.branch(), "feat")
        self.assertEqual((self.path / "README.md").read_text(), "wip")
        self.assertEqual(git(self.path, "rev-parse", "main"), git(self.path, "rev-parse", "origin/main"))

    def test_pulls_when_already_on_the_default_branch(self):
        self.fx.push_upstream("svc")
        self.assertEqual(self.ops.update_default(self.repo).message, "pulled main")

    def test_already_up_to_date(self):
        self.on_feature_branch()
        self.assertEqual(self.ops.update_default(self.repo).message, "main already up to date")

    def test_skips_without_a_local_or_remote_default_branch(self):
        self.on_feature_branch()
        git(self.path, "branch", "-q", "-D", "main")
        self.assertEqual(self.ops.update_default(self.repo).message, "skipped: no local 'main' branch")
        solo = self.fx.local_repo("solo")
        git(solo, "checkout", "-q", "-b", "feat")
        self.assertEqual(self.ops.update_default(self.repository(solo)).message, "skipped: no origin/main")

    def test_refuses_a_diverged_default_branch(self):
        self.on_feature_branch()
        git(self.path, "branch", "-f", "main", git(self.path, "commit-tree", "HEAD^{tree}", "-p", "main", "-m", "local"))
        before = git(self.path, "rev-parse", "main")
        self.fx.push_upstream("svc")
        result = self.ops.update_default(self.repo)
        self.assertEqual((result.result, result.message), ("error", "main has diverged from origin/main"))
        self.assertEqual(git(self.path, "rev-parse", "main"), before)

    def test_git_refuses_a_default_branch_checked_out_in_another_worktree(self):
        self.on_feature_branch()
        git(self.path, "worktree", "add", "-q", str(self.fx.base / "wt"), "main")
        self.fx.push_upstream("svc")
        result = self.ops.update_default(self.repo)
        self.assertEqual(result.result, "error")
        self.assertEqual(git(self.fx.base / "wt", "rev-list", "--count", "HEAD..origin/main"), "1")

    def test_stops_when_fetch_fails(self):
        self.on_feature_branch()
        git(self.path, "remote", "set-url", "origin", str(self.fx.base / "missing.git"))
        self.assertEqual(self.ops.update_default(self.repo).result, "error")


class TestStash(OperationsTestCase):
    def test_round_trip_including_untracked(self):
        self.assertEqual(self.ops.stash(self.repo).result, "skipped")
        self.assertEqual(self.ops.stash_pop(self.repo).result, "skipped")
        (self.path / "scratch.txt").write_text("keep me")
        self.assertTrue(self.ops.stash(self.repo).succeeded)
        self.assertFalse((self.path / "scratch.txt").exists())
        self.assertIn("rcc 2026-01-01 09:00", git(self.path, "stash", "list"))
        self.assertTrue(self.ops.stash_pop(self.repo).succeeded)
        self.assertTrue((self.path / "scratch.txt").exists())


class TestPrune(OperationsTestCase):
    def local_branches(self):
        return sorted(git(self.path, "branch", "--format=%(refname:short)").split())

    def test_deletes_the_chosen_merged_and_gone_branches_and_returns_what_undo_needs(self):
        git(self.path, "branch", "merged-a")
        git(self.path, "branch", "merged-b")
        self.fx.gone_branch(self.path, "squashed")
        shas = {name: git(self.path, "rev-parse", name) for name in ("merged-a", "squashed")}
        result = self.ops.prune(self.repo, {"branches": ["merged-a", "squashed"]})
        self.assertEqual((result.result, result.message), ("ok", "deleted 2: merged-a, squashed"))
        self.assertEqual(result.data, {"deleted": [{"name": n, "sha": shas[n]} for n in ("merged-a", "squashed")]})
        self.assertEqual(self.local_branches(), ["main", "merged-b"])

    def test_never_deletes_a_branch_that_is_not_prunable_now(self):
        git(self.path, "checkout", "-q", "-b", "unmerged")
        self.fx.commit(self.path, "wip", "wip.txt")
        git(self.path, "checkout", "-q", "main")
        git(self.path, "branch", "merged")
        result = self.ops.prune(self.repo, {"branches": ["unmerged", "main", "merged", "missing"]})
        self.assertEqual(result.message, "deleted 1: merged; kept unmerged, main, missing (no longer prunable)")
        self.assertEqual(self.local_branches(), ["main", "unmerged"])
        result = self.ops.prune(self.repo, {"branches": ["unmerged"]})
        self.assertEqual((result.result, result.message), ("skipped", "skipped: nothing to prune (unmerged no longer prunable)"))
        self.assertEqual(self.ops.prune(self.repo, {"branches": []}).message, "skipped: nothing to prune")

    def test_rejects_a_malformed_request(self):
        for body in ({}, {"branches": "merged"}, {"branches": [1]}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.ops.prune(self.repo, body)

    def test_reports_branches_git_refused(self):
        git(self.path, "branch", "keep-me")
        git(self.path, "branch", "delete-me")
        real_run = self.repo.run

        def refuse_keep_me(*args):
            if args[:2] == ("branch", "-d") and args[-1] == "keep-me":
                return GitResult(1, "", "error: branch 'keep-me' is locked")
            return real_run(*args)

        with mock.patch.object(self.repo, "run", side_effect=refuse_keep_me):
            result = self.ops.prune(self.repo, {"branches": ["keep-me", "delete-me"]})
            self.assertEqual((result.result, result.message), ("ok", "deleted 1: delete-me; could not delete keep-me"))
            self.assertIn("locked", result.output)
            failed = self.ops.prune(self.repo, {"branches": ["keep-me"]})
        self.assertEqual((failed.result, failed.message, failed.data), ("error", "error: branch 'keep-me' is locked", None))

    def test_undo_recreates_the_deleted_branches(self):
        git(self.path, "branch", "merged")
        self.fx.gone_branch(self.path, "squashed")
        before = {n: git(self.path, "rev-parse", n) for n in ("merged", "squashed")}
        deleted = self.ops.prune(self.repo, {"branches": ["merged", "squashed"]}).data
        result = self.ops.restore_branches(self.repo, {"branches": deleted["deleted"]})
        self.assertEqual((result.result, result.message), ("ok", "restored 2: merged, squashed"))
        self.assertEqual({n: git(self.path, "rev-parse", n) for n in before}, before)

    def test_undo_reports_branches_that_already_exist_again(self):
        sha = git(self.path, "rev-parse", "HEAD")
        result = self.ops.restore_branches(self.repo, {"branches": [{"name": "fresh", "sha": sha}, {"name": "main", "sha": sha}]})
        self.assertEqual((result.result, result.message), ("ok", "restored 1: fresh; could not restore main"))
        result = self.ops.restore_branches(self.repo, {"branches": [{"name": "main", "sha": sha}]})
        self.assertEqual((result.result, result.message), ("error", "could not restore main"))
        self.assertIn("already exists", result.output)

    def test_undo_validates_everything_before_changing_anything(self):
        sha = git(self.path, "rev-parse", "HEAD")
        bad = ({}, {"branches": []}, {"branches": ["x"]},
               {"branches": [{"name": "ok", "sha": sha}, {"name": "-D", "sha": sha}]},
               {"branches": [{"name": "ok", "sha": "--force"}]})
        for body in bad:
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.ops.restore_branches(self.repo, body)
        self.assertEqual(self.local_branches(), ["main"])


if __name__ == "__main__":
    unittest.main()

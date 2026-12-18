import subprocess
import unittest
from pathlib import Path
from unittest import mock

from helpers import GitTestCase, git
from rcc.gitcmd import Git, GitResult
from rcc.repository import Commit, PorcelainParser, Repository, RepoStatus, web_url

ALIASES = {"github-personal": "github.com", "bb": "bitbucket.corp.com"}


class TestWebUrl(unittest.TestCase):
    def test_converts_common_remote_formats(self):
        cases = {
            "git@github.com:acme/api.git": "https://github.com/acme/api",
            "ssh://git@gitlab.com/group/sub/api.git": "https://gitlab.com/group/sub/api",
            "https://github.com/acme/api.git": "https://github.com/acme/api",
            "https://user:token@bitbucket.org/acme/api": "https://bitbucket.org/acme/api",
            "http://example.com/acme/api/": "https://example.com/acme/api",
        }
        for remote, expected in cases.items():
            with self.subTest(remote=remote):
                self.assertEqual(web_url(remote), expected)

    def test_ssh_urls_drop_user_and_port(self):
        cases = {
            "ssh://git@bitbucket.corp.com:7999/proj/repo.git": "https://bitbucket.corp.com/proj/repo",
            "ssh://bitbucket.corp.com:7999/proj/repo": "https://bitbucket.corp.com/proj/repo",
            "ssh://git-codecommit.eu-west-1.amazonaws.com/v1/repos/x": "https://git-codecommit.eu-west-1.amazonaws.com/v1/repos/x",
            "ssh://deploy:secret@host.example.com/team/app.git/": "https://host.example.com/team/app",
        }
        for remote, expected in cases.items():
            with self.subTest(remote=remote):
                self.assertEqual(web_url(remote), expected)

    def test_scp_like_remotes_accept_any_user(self):
        cases = {
            "org-1234@github.com:org/repo.git": "https://github.com/org/repo",
            "me@host.example.com:/abs/repo.git": "https://host.example.com/abs/repo",
            "host.example.com:team/repo": "https://host.example.com/team/repo",
        }
        for remote, expected in cases.items():
            with self.subTest(remote=remote):
                self.assertEqual(web_url(remote), expected)

    def test_local_paths_and_file_urls_are_not_remotes(self):
        for remote in ("/local/path/repo.git", "C:/code/x", "C:\\code\\x", "file:///srv/git/repo.git", "../up/repo", "ssh://host"):
            with self.subTest(remote=remote):
                self.assertIsNone(web_url(remote))

    def test_dotless_ssh_hosts_are_resolved_through_the_resolver(self):
        asked = []

        def resolve(host):
            asked.append(host)
            return ALIASES.get(host)

        cases = {
            "git@github-personal:acme/api.git": "https://github.com/acme/api",
            "ssh://git@bb:7999/proj/repo.git": "https://bitbucket.corp.com/proj/repo",
            "git@unknown-alias:acme/api.git": "https://unknown-alias/acme/api",
        }
        for remote, expected in cases.items():
            with self.subTest(remote=remote):
                self.assertEqual(web_url(remote, resolve), expected)
        self.assertEqual(asked, ["github-personal", "bb", "unknown-alias"])

    def test_hosts_with_a_dot_and_http_remotes_never_reach_the_resolver(self):
        def resolve(host):
            raise AssertionError(f"unexpected lookup of {host}")

        for remote in ("git@github.com:acme/api.git", "https://github.com/acme/api", "https://intranet/acme/api"):
            with self.subTest(remote=remote):
                self.assertIsNotNone(web_url(remote, resolve))


class TestRepositoryWebUrl(unittest.TestCase):
    def test_resolves_aliases_through_git_and_caches_per_host(self):
        ssh_calls = []

        def runner(cmd, **kwargs):
            if cmd[0] == "ssh":
                ssh_calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, "user git\nhostname github.com\n", "")
            return subprocess.CompletedProcess(cmd, 0, b"git@github-personal:acme/api.git\n", b"")

        repo = Repository(Path("/repo"), "api", Git(runner=runner))
        self.assertEqual(repo.web_url(), "https://github.com/acme/api")
        self.assertEqual(repo.web_url(), "https://github.com/acme/api")
        self.assertEqual(len(ssh_calls), 1)


class TestCommit(unittest.TestCase):
    def test_parse(self):
        commit = Commit.parse("abc123\x1ffix: thing\x1fAda\x1f2 days ago\x1f1700000000")
        self.assertEqual(commit, Commit("abc123", "fix: thing", "Ada", "2 days ago", 1700000000))


class TestRepoStatus(unittest.TestCase):
    def test_change_counts(self):
        status = RepoStatus("r", "/r", staged=1, unstaged=2, conflicts=1)
        self.assertEqual(status.tracked_changes, 4)
        self.assertTrue(status.has_changes)
        self.assertTrue(RepoStatus("r", "/r", untracked=1).has_changes)
        self.assertFalse(RepoStatus("r", "/r").has_changes)

    def test_to_dict_uses_api_field_names(self):
        data = RepoStatus("r", "/r", fetched_at=5, commit=Commit("h", "s", "a", "now", 1)).to_dict()
        self.assertEqual(data["fetchedAt"], 5)
        self.assertNotIn("fetched_at", data)
        self.assertEqual(data["commit"]["subject"], "s")


class TestPorcelainParser(unittest.TestCase):
    def parse(self, text):
        return PorcelainParser(RepoStatus("r", "/r")).feed(text)

    def test_branch_headers(self):
        s = self.parse("# branch.oid abc\n# branch.head main\n# branch.upstream origin/main\n# branch.ab +2 -3")
        self.assertEqual((s.branch, s.upstream, s.ahead, s.behind, s.detached), ("main", "origin/main", 2, 3, False))

    def test_detached_head(self):
        s = self.parse("# branch.head (detached)")
        self.assertTrue(s.detached)
        self.assertIsNone(s.branch)

    def test_file_entries(self):
        s = self.parse("\n".join([
            "1 M. N... 100644 100644 100644 a b staged.txt",
            "1 .M N... 100644 100644 100644 a b unstaged.txt",
            "1 MM N... 100644 100644 100644 a b both.txt",
            "2 R. N... 100644 100644 100644 a b R100 new.txt\told.txt",
            "u UU N... 100644 100644 100644 100644 a b c conflict.txt",
            "? untracked.txt",
            "! ignored.txt",
        ]))
        self.assertEqual((s.staged, s.unstaged, s.conflicts, s.untracked), (3, 2, 1, 1))


class TestRepositoryStatus(GitTestCase):
    def test_clean_clone(self):
        path = self.fx.remote_repo("svc")
        git(path, "remote", "set-url", "origin", "git@github.com:acme/svc.git")
        s = self.repository(path).status()
        self.assertIsNone(s.error)
        self.assertEqual((s.name, s.branch, s.default, s.upstream), ("svc", "main", "main", "origin/main"))
        self.assertEqual((s.ahead, s.behind, s.tracked_changes, s.untracked, s.stashes), (0, 0, 0, 0, 0))
        self.assertEqual(s.commit.subject, "initial")
        self.assertEqual(s.web, "https://github.com/acme/svc")

    def test_repr_names_the_repo(self):
        self.assertEqual(repr(self.repository(self.fx.local_repo("svc"))), "Repository('svc')")

    def test_counts_changes_and_stashes(self):
        path = self.fx.remote_repo("svc")
        (path / "README.md").write_text("changed")
        (path / "new.txt").write_text("n")
        git(path, "add", "new.txt")
        (path / "loose.txt").write_text("u")
        s = self.repository(path).status()
        self.assertEqual((s.staged, s.unstaged, s.untracked), (1, 1, 1))
        git(path, "stash", "-q", "-u")
        self.assertEqual(self.repository(path).status().stashes, 1)

    def test_ahead_behind_and_fetch_time(self):
        path = self.fx.remote_repo("svc")
        self.fx.push_upstream("svc", 2)
        git(path, "fetch", "-q")
        self.fx.commit(path, "local")
        s = self.repository(path).status()
        self.assertEqual((s.ahead, s.behind), (1, 2))
        self.assertIsNotNone(s.fetched_at)

    def test_merge_conflicts(self):
        path = self.fx.local_repo("svc")
        self.fx.commit(path, "base", "f.txt", "base\n")
        git(path, "checkout", "-q", "-b", "other")
        self.fx.commit(path, "theirs", "f.txt", "theirs\n")
        git(path, "checkout", "-q", "main")
        self.fx.commit(path, "ours", "f.txt", "ours\n")
        git(path, "merge", "-q", "other", check=False)
        self.assertEqual(self.repository(path).status().conflicts, 1)

    def test_broken_repo_reports_error(self):
        broken = self.fx.root / "broken"
        (broken / ".git").mkdir(parents=True)
        s = self.repository(broken).status()
        self.assertTrue(s.error)
        self.assertIsNone(s.commit)

    def test_repo_without_commits_or_remote(self):
        empty = self.fx.root / "empty"
        empty.mkdir()
        git(empty, "init", "-q", "-b", "main")
        s = self.repository(empty).status()
        self.assertIsNone(s.error)
        self.assertIsNone(s.commit)
        self.assertIsNone(s.web)


class TestRepositoryBranches(GitTestCase):
    def test_default_branch_from_origin_head(self):
        self.assertEqual(self.repository(self.fx.remote_repo("svc", branch="develop")).default_branch(), "develop")

    def test_default_branch_fallbacks(self):
        path = self.fx.remote_repo("svc")
        git(path, "remote", "set-head", "origin", "-d")
        self.assertEqual(self.repository(path).default_branch(), "main")
        self.assertEqual(self.repository(self.fx.local_repo("old", branch="master")).default_branch(), "master")
        self.assertEqual(self.repository(self.fx.local_repo("odd", branch="trunk")).default_branch(), "main")

    def test_branch_name_validation(self):
        repo = self.repository(self.fx.local_repo("svc"))
        self.assertTrue(repo.is_valid_branch_name("feat/x-1"))
        for bad in ("", "-rf", "a..b", "has space", "end."):
            with self.subTest(name=bad):
                self.assertFalse(repo.is_valid_branch_name(bad))

    def test_lists_local_and_remote_without_duplicates(self):
        path = self.fx.remote_repo("svc")
        self.fx.push_branch("svc", "feature/remote-only")
        git(path, "fetch", "-q")
        git(path, "branch", "local-only")
        data = self.repository(path).branches()
        by_name = {b["name"]: b for b in data["branches"]}
        self.assertEqual(data["current"], "main")
        self.assertEqual(sorted(by_name), ["feature/remote-only", "local-only", "main"])
        self.assertTrue(by_name["main"]["local"])
        self.assertFalse(by_name["feature/remote-only"]["local"])
        self.assertEqual(by_name["main"]["sha"], git(path, "rev-parse", "--short", "main"))
        self.assertEqual(by_name["main"]["ts"], int(git(path, "log", "-1", "--format=%ct", "main")))
        self.assertEqual({k: by_name["main"][k] for k in ("upstream", "ahead", "behind", "gone")},
                         {"upstream": "origin/main", "ahead": 0, "behind": 0, "gone": False})
        self.assertEqual(by_name["local-only"]["upstream"], None)
        self.assertNotIn("ahead", by_name["feature/remote-only"])

    def test_branches_compare_with_their_upstream(self):
        path = self.fx.remote_repo("svc")
        self.fx.push_upstream("svc", count=2)
        git(path, "fetch", "-q")
        self.fx.commit(path, "mine")
        self.fx.gone_branch(path, "squashed")
        by_name = {b["name"]: b for b in self.repository(path).branches()["branches"]}
        self.assertEqual((by_name["main"]["ahead"], by_name["main"]["behind"]), (1, 2))
        self.assertTrue(by_name["squashed"]["gone"])
        self.assertEqual((by_name["squashed"]["ahead"], by_name["squashed"]["behind"]), (0, 0))

    def test_listing_branches_outside_a_repo_raises(self):
        not_a_repo = self.fx.root / "plain"
        not_a_repo.mkdir()
        with self.assertRaises(RuntimeError):
            self.repository(not_a_repo).branches()


class TestPrunableBranches(GitTestCase):
    def setUp(self):
        super().setUp()
        self.path = self.fx.remote_repo("svc")
        self.repo = self.repository(self.path)

    def names(self):
        return {b["name"]: (b["reason"], b["unmerged"]) for b in self.repo.prunable_branches()["branches"]}

    def test_merged_and_gone_branches_are_listed(self):
        git(self.path, "branch", "merged")
        self.fx.gone_branch(self.path, "squashed")
        git(self.path, "checkout", "-q", "-b", "live")
        self.fx.commit(self.path, "live work", "live.txt")
        git(self.path, "push", "-q", "-u", "origin", "live")
        git(self.path, "checkout", "-q", "-b", "local-only")
        git(self.path, "checkout", "-q", "main")
        self.assertEqual(self.names(), {"merged": ("merged", 0), "squashed": ("gone", 1)})
        data = self.repo.prunable_branches()
        self.assertEqual(data["default"], "main")
        self.assertIsNotNone(data["fetchedAt"])
        squashed = next(b for b in data["branches"] if b["name"] == "squashed")
        self.assertEqual((squashed["sha"], squashed["subject"]), (git(self.path, "rev-parse", "squashed"), "work on squashed"))

    def test_never_lists_the_current_default_or_a_worktree_branch(self):
        git(self.path, "branch", "in-worktree")
        git(self.path, "worktree", "add", "-q", str(self.fx.base / "wt"), "in-worktree")
        git(self.path, "checkout", "-q", "-b", "current")
        self.assertEqual(self.names(), {})

    def test_without_a_local_default_branch(self):
        self.fx.gone_branch(self.path, "squashed")
        git(self.path, "checkout", "-q", "-b", "feat")
        git(self.path, "branch", "-q", "-D", "main")
        self.assertEqual(self.names(), {"squashed": ("gone", 0)})

    def test_git_failures(self):
        real_run = self.repo.run
        with mock.patch.object(self.repo, "run", side_effect=lambda *a: GitResult(1, "", "fatal: broken")
                               if a[0] == "for-each-ref" else real_run(*a)), self.assertRaises(RuntimeError):
            self.repo.prunable_branches()
        self.assertEqual(self.repo._count("nope..also-nope"), 0)


class TestGitDir(GitTestCase):
    def test_regular_and_worktree(self):
        main = self.fx.local_repo("main-repo")
        worktree = self.fx.root / "wt"
        git(main, "worktree", "add", "-q", str(worktree), "-b", "feat")
        self.assertEqual(self.repository(main).git_dir(), main / ".git")
        self.assertTrue((self.repository(worktree).git_dir() / "HEAD").exists())

    def test_unrecognised_dot_git_file(self):
        odd = self.fx.root / "odd"
        odd.mkdir()
        (odd / ".git").write_text("something else")
        self.assertEqual(self.repository(odd).git_dir(), odd / ".git")
        self.assertEqual(self.repository(odd).common_dir(), odd / ".git")


class TestFingerprint(GitTestCase):
    def setUp(self):
        super().setUp()
        self.path = self.fx.remote_repo("svc")
        self.repo = self.repository(self.path)

    def assert_changes(self, action):
        before = self.repo.fingerprint()
        action()
        self.assertNotEqual(self.repo.fingerprint(), before)

    def test_is_stable_while_nothing_happens_even_across_status_calls(self):
        (self.path / "README.md").write_text("edited\n")
        before = self.repo.fingerprint()
        self.repo.status()
        self.assertEqual(self.repo.fingerprint(), before)
        self.assertRegex(before, r"^[0-9a-f]{16}$")

    def test_changes_when_a_terminal_changes_the_repo(self):
        (self.path / "new.txt").write_text("x\n")
        actions = {
            "stage": lambda: git(self.path, "add", "new.txt"),
            "commit": lambda: git(self.path, "commit", "-q", "-m", "add new"),
            "push": lambda: git(self.path, "push", "-q", "origin", "main"),
            "stash": lambda: ((self.path / "new.txt").write_text("y\n"), git(self.path, "stash", "-q")),
            "switch": lambda: git(self.path, "checkout", "-q", "-b", "feature-branch"),
            "fetch": lambda: git(self.path, "fetch", "-q"),
        }
        for name, action in actions.items():
            with self.subTest(name):
                self.assert_changes(action)

    def test_worktree_sees_stashes_made_in_the_main_checkout(self):
        worktree = self.fx.root / "wt"
        git(self.path, "worktree", "add", "-q", str(worktree), "-b", "feat")
        linked = self.repository(worktree)
        self.assertEqual(linked.common_dir(), (self.path / ".git").resolve())
        before = linked.fingerprint()
        (self.path / "README.md").write_text("stash me\n")
        git(self.path, "stash", "-q")
        self.assertNotEqual(linked.fingerprint(), before)

    def test_detached_head_and_a_broken_dot_git_still_give_a_value(self):
        git(self.path, "checkout", "-q", "--detach")
        self.assertRegex(self.repo.fingerprint(), r"^[0-9a-f]{16}$")
        odd = self.fx.root / "odd"
        odd.mkdir()
        (odd / ".git").write_text("gitdir: missing")
        self.assertRegex(self.repository(odd).fingerprint(), r"^[0-9a-f]{16}$")


if __name__ == "__main__":
    unittest.main()

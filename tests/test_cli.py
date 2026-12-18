import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import GitTestCase, git
from rcc import __version__, cli
from rcc.commands import Command, CommandRegistry
from rcc.web import NoFreePortError


class TestParseArgs(unittest.TestCase):
    def test_defaults(self):
        args = cli.parse_args([])
        self.assertEqual((args.folder, args.depth, args.port, args.no_browser), (None, 1, 8765, False))

    def test_rejects_depth_out_of_range(self):
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            cli.parse_args(["--depth", "9"])

    def test_version(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as stopped:
            cli.parse_args(["--version"])
        self.assertEqual((stopped.exception.code, out.getvalue().strip()), (0, f"rcc {__version__}"))

    def test_no_command_means_serve(self):
        args = cli.parse_args(["~/code", "--port", "9000"])
        self.assertEqual((args.command, args.folder, args.port), ("serve", "~/code", 9000))

    def test_headless_commands_take_filters(self):
        args = cli.parse_args(["pull", "~/code", "--behind", "--dirty", "--name", "api-*", "--jobs", "3", "--json"])
        self.assertEqual((args.command, args.folder, args.filters, args.name, args.jobs, args.json),
                         ("pull", "~/code", ["behind", "dirty"], "api-*", 3, True))
        self.assertEqual((cli.parse_args(["status"]).filters, cli.parse_args(["status"]).search), ([], ""))

    def test_jobs_must_be_positive(self):
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            cli.parse_args(["fetch", "--jobs", "0"])

    def test_help_lists_every_command(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            cli.parse_args(["--help"])
        for command in cli.COMMANDS:
            self.assertIn(command, out.getvalue())


class TestMain(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name).resolve()
        self.server = mock.Mock()
        self.server.serve_forever.side_effect = KeyboardInterrupt
        self.factory_calls = []

    def tearDown(self):
        self._tmp.cleanup()

    def factory(self, app, port):
        self.factory_calls.append((app, port))
        return self.server, port + 1

    def run_main(self, argv, factory=None):
        out = io.StringIO()
        with mock.patch.object(cli.threading, "Timer") as timer, redirect_stdout(out):
            self.assertEqual(cli.main(argv, server_factory=factory or self.factory), 0)
        return out.getvalue(), timer

    def test_starts_server_and_opens_browser(self):
        out, timer = self.run_main([str(self.folder), "--depth", "2", "--port", "9100"])
        app, port = self.factory_calls[0]
        self.assertEqual((app.workspace.root, app.workspace.depth, port), (self.folder, 2, 9100))
        self.assertIn("http://127.0.0.1:9101/", out)
        self.assertIn("0 repos, depth 2", out)
        self.assertIn("bye", out)
        timer.assert_called_once()
        self.server.server_close.assert_called_once()

    def test_no_browser_and_root_flag(self):
        _, timer = self.run_main(["--root", str(self.folder), "--no-browser"])
        self.assertEqual(self.factory_calls[0][0].workspace.root, self.folder)
        timer.assert_not_called()

    def test_exits_on_bad_folder_missing_git_or_no_port(self):
        with self.assertRaises(SystemExit):
            self.run_main([str(self.folder / "missing")])
        with mock.patch.object(cli.shutil, "which", return_value=None), self.assertRaises(SystemExit):
            self.run_main([str(self.folder)])
        with self.assertRaises(SystemExit):
            self.run_main([str(self.folder)], factory=mock.Mock(side_effect=NoFreePortError))

    def test_banner_lists_your_commands(self):
        app = cli.build_app(self.folder, 1)
        self.assertNotIn("your commands", cli.banner(app, "http://x/"))
        app.operations.commands = CommandRegistry([Command("t", "Tests", ("make",)), Command("l", "Lint", ("make",))])
        self.assertIn("your commands: Tests, Lint", cli.banner(app, "http://x/"))

    def test_app_excludes_its_own_folder(self):
        app = cli.build_app(self.folder, 1)
        self.assertEqual(app.workspace._exclude, cli.APP_DIR)


class TestHeadless(GitTestCase):
    """The headless commands against real repos: `api` is behind its upstream, `web` has an uncommitted change."""

    def setUp(self):
        super().setUp()
        self.api = self.fx.remote_repo("api")
        self.web = self.fx.remote_repo("web")
        self.fx.push_upstream("api")
        git(self.api, "fetch", "-q")
        (self.web / "README.md").write_text("changed\n")

    def run_cli(self, *argv):
        out = io.StringIO()
        code = cli.main([argv[0], str(self.fx.root), *argv[1:]], out=out)
        return code, out.getvalue()

    def test_status_table(self):
        code, out = self.run_cli("status")
        rows = {line.split()[0]: line.split() for line in out.splitlines()[1:]}
        self.assertEqual(code, 0)
        self.assertEqual(rows["api"][:3], ["api", "main", "1"])
        self.assertEqual(rows["web"][:3], ["web", "main", "1"])
        self.assertEqual(out.splitlines()[0].index("CHANGED"), out.splitlines()[2].index("1"))

    def test_status_json_with_filters(self):
        code, out = self.run_cli("status", "--behind", "--json")
        data = json.loads(out)
        self.assertEqual((code, data["root"]), (0, str(self.fx.root)))
        self.assertEqual([(r["name"], r["behind"]) for r in data["repos"]], [("api", 1)])
        self.assertEqual([r["name"] for r in json.loads(self.run_cli("status", "--name", "W*", "--json")[1])["repos"]], ["web"])

    def test_pull_only_the_repos_that_are_behind(self):
        code, out = self.run_cli("pull", "--behind")
        self.assertEqual(code, 0)
        self.assertIn("api   ok      pulled main", out)
        self.assertNotIn("web", out)
        self.assertTrue(out.rstrip().endswith("pull: 1 ok, 0 skipped, 0 failed"))
        self.assertEqual(self.repository(self.api).status().behind, 0)

    def test_update_default_leaves_the_checked_out_branch_alone(self):
        git(self.api, "checkout", "-q", "-b", "feat")
        code, out = self.run_cli("update-default", "--name", "api")
        self.assertEqual(code, 0)
        self.assertIn("main updated: 1 new commit(s)", out)
        self.assertEqual(git(self.api, "branch", "--show-current"), "feat")

    def test_failures_exit_1_and_show_git_output(self):
        git(self.web, "remote", "set-url", "origin", str(self.fx.base / "missing.git"))
        code, out = self.run_cli("fetch", "--json")
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual((data["command"], data["summary"]), ("fetch", {"ok": 1, "skipped": 0, "error": 1}))
        web = next(r for r in data["results"] if r["repo"] == "web")
        self.assertEqual(web["result"], "error")
        code, out = self.run_cli("fetch", "--name", "web")
        self.assertEqual(code, 1)
        self.assertIn("\nweb:\n  ", out)

    def test_a_broken_repo_makes_status_exit_1(self):
        (self.fx.root / "broken" / ".git").mkdir(parents=True)
        code, out = self.run_cli("status", "--errors")
        self.assertEqual(code, 1)
        self.assertIn("broken", out)
        self.assertIn("error:", out)

    def test_nothing_matched(self):
        for argv in (("status", "--errors"), ("sync", "--errors")):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_cli(*argv), (0, f"No repos matched in {self.fx.root} (depth 1).\n"))
        self.assertEqual(json.loads(self.run_cli("pull", "--errors", "--json")[1])["results"], [])

    def test_real_stdout_replaces_characters_the_console_cannot_encode(self):
        console = mock.Mock(spec=["write", "reconfigure"])
        with mock.patch.object(cli.sys, "stdout", console):
            cli.main(["status", str(self.fx.root), "--errors"])
        console.reconfigure.assert_called_once_with(errors="replace")
        with mock.patch.object(cli.sys, "stdout", io.StringIO()) as plain:
            cli.main(["status", str(self.fx.root), "--errors"])
        self.assertIn("No repos matched", plain.getvalue())


if __name__ == "__main__":
    unittest.main()

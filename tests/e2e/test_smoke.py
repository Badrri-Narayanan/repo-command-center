"""Browser smoke test: the real server, real repos and the real page in headless Chromium.

Not part of the unit suite (this folder has no __init__.py, so `unittest discover -s tests` skips it).
Needs Playwright, a test-only dependency:

    uv run --with playwright playwright install chromium
    uv run --with playwright python -m unittest discover -s tests/e2e -v
"""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from helpers import Fixture, git  # noqa: E402
from rcc.commands import Command, CommandRegistry  # noqa: E402
from rcc.gitcmd import Git  # noqa: E402
from rcc.openers import Opener, OpenerRegistry  # noqa: E402
from rcc.operations import Operations  # noqa: E402
from rcc.web import App, make_server  # noqa: E402
from rcc.workspace import Workspace  # noqa: E402

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError as missing:  # pragma: no cover
    raise unittest.SkipTest("Playwright is not installed") from missing

TIMEOUT_MS = 10_000

# Surfaces Content-Security-Policy violations as console errors, so the error check below catches them
# even where the browser would only report them to the page.
REPORT_CSP_VIOLATIONS = """
document.addEventListener("securitypolicyviolation", e =>
  console.error(`CSP violation: ${e.violatedDirective} blocked ${e.blockedURI || "inline code"}`));
"""
SKIP_HELP = 'localStorage.setItem("rcc.helpSeen", "true");'
# One of "your own commands": prints the repo's folder name and fails in beta.
CHECK = "import os, sys; name = os.path.basename(os.getcwd()); print('checked', name); sys.exit(name == 'beta')"


class SmokeTest(unittest.TestCase):
    """Each test gets fresh repos, a fresh server and a fresh browser context.

    alpha: clean, 2 commits behind origin, a tag, and a remote-only branch feat/x.
    beta:  one modified tracked file and one stash entry.
    other/gamma: in a second folder, for the folder picker.
    """

    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = Fixture(Path(self._tmp.name).resolve())
        self.make_repos()
        self.launched = []
        self.start_server()
        self.errors = []
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.context.add_init_script(REPORT_CSP_VIOLATIONS)
        self.page = self.context.new_page()
        self.page.set_default_timeout(TIMEOUT_MS)
        self.page.on("console", lambda msg: msg.type == "error" and self.errors.append(msg.text))
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.dialogs = []
        self.page.on("dialog", lambda dialog: (self.dialogs.append(dialog.message), dialog.accept()))

    def tearDown(self):
        self.assertEqual(self.errors, [], "the page logged errors")

    def make_repos(self):
        alpha = self.fx.remote_repo("alpha")
        git(alpha, "tag", "-a", "v1.0", "-m", "first release")
        self.fx.push_branch("alpha", "feat/x")
        git(self.fx.upstream("alpha"), "checkout", "-q", "main")
        self.fx.push_upstream("alpha", count=2)
        git(alpha, "fetch", "-q")

        beta = self.fx.remote_repo("beta")
        (beta / "notes.txt").write_bytes(b"to stash\n")
        git(beta, "add", "notes.txt")
        git(beta, "stash", "push", "-q", "-m", "half-done idea")
        (beta / "README.md").write_bytes(b"hello\nedited\n")

        self.other = self.fx.base / "elsewhere"
        self.fx.root = self.other
        self.fx.local_repo("gamma")
        self.fx.root = self.fx.base / "repos"

    def start_server(self):
        openers = OpenerRegistry([Opener("tool", "Tool", "T", "editor", ("tool", "{path}"))])
        commands = CommandRegistry([Command("check", "Check", (sys.executable, "-c", CHECK))])
        operations = Operations(openers=openers, launcher=lambda cmd, cwd: self.launched.append(cmd), commands=commands)
        app = App(Workspace(self.fx.root, 1, Git()), operations, openers)
        server, port = make_server(app, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{port}/"

    def open(self, skip_help=True):
        if skip_help:
            self.context.add_init_script(SKIP_HELP)
        self.page.goto(self.url)
        expect(self.page.locator(".tile .row")).to_have_count(2)

    def tile(self, name):
        return self.page.locator(f'.tile[data-name="{name}"]')

    def test_tiles_show_status_badges_and_the_first_visit_guide(self):
        self.open(skip_help=False)
        help_dialog = self.page.locator("#help")
        expect(help_dialog).to_be_visible()
        help_dialog.locator("[data-close]").click()
        expect(help_dialog).to_be_hidden()

        expect(self.tile("alpha").locator(".badge.behind")).to_have_text("↓ 2")
        expect(self.tile("alpha").locator(".branch.default")).to_contain_text("main")
        expect(self.tile("beta").locator(".badge.dirty")).to_have_text("± 1")
        expect(self.tile("beta").locator(".badge.stash")).to_have_text("⧉ 1")
        expect(self.page.locator("#root")).to_contain_text("2 repos")

    def test_filter_select_all_and_bulk_pull(self):
        self.open()
        self.page.locator('.chip[data-filter="behind"]').click()
        expect(self.page.locator(".tile")).to_have_count(1)
        self.page.locator("#selAll").check()
        expect(self.page.locator("#selCount")).to_have_text("1")
        self.page.locator('#bulk [data-bulk="pull"]').click()

        result = self.tile("alpha").locator(".result")
        expect(result).to_have_class("result ok")
        expect(result).to_contain_text("Pull")
        expect(self.tile("alpha").locator(".badge.behind")).to_have_count(0)
        expect(self.page.locator("#logList li.ok")).to_have_count(1)
        self.assertEqual(git(self.fx.root / "alpha", "rev-list", "--count", "HEAD..@{u}"), "0")

    def test_fetch_all_reports_on_every_tile(self):
        self.open()
        self.page.locator("#fetchAll").click()
        for name in ("alpha", "beta"):
            expect(self.tile(name).locator(".result.ok")).to_contain_text("Fetch")
        expect(self.page.locator("#toast")).to_contain_text("2 ok")

    def test_branch_picker_checks_out_a_remote_only_branch(self):
        self.open()
        self.tile("alpha").locator('[data-act="branches"]').click()
        popover = self.page.locator("#popover")
        popover.locator(".pop-filter").fill("feat")
        item = popover.locator('[data-branch="feat/x"]')
        expect(item).to_contain_text("remote")
        item.click()

        expect(self.tile("alpha").locator(".branch.other")).to_contain_text("feat/x")
        self.assertEqual(git(self.fx.root / "alpha", "branch", "--show-current"), "feat/x")

    def test_inspector_walks_every_tab(self):
        self.open()
        self.tile("alpha").locator(".badge.behind").click()
        inspector = self.page.locator("#inspector")
        expect(inspector).to_be_visible()
        expect(inspector.locator("#inspTitle")).to_have_text("alpha")
        expect(inspector.locator("#inspList .irow")).to_have_count(2)
        expect(inspector.locator("#inspDetail .dfile")).to_have_count(1)

        inspector.locator('[data-itab="tags"]').click()
        expect(inspector.locator("#inspList .irow")).to_contain_text("v1.0")
        expect(inspector.locator("#inspDetail")).to_contain_text("first release")
        inspector.locator("[data-close]").click()
        expect(inspector).to_be_hidden()

        self.tile("beta").locator(".badge.dirty").click()
        expect(inspector.locator("#inspList .irow")).to_contain_text("README.md")
        expect(inspector.locator("#inspDetail .dtable tr.add")).to_contain_text("edited")

        inspector.locator('[data-itab="stashes"]').click()
        expect(inspector.locator("#inspList .irow")).to_contain_text("half-done idea")
        expect(inspector.locator("#inspDetail")).to_contain_text("notes.txt")

        inspector.locator('[data-itab="history"]').click()
        expect(inspector.locator("#inspList .irow")).to_contain_text("initial")

    def test_pin_survives_a_reload(self):
        self.open()
        self.tile("beta").locator('[data-act="pin"]').click()
        expect(self.tile("beta").locator(".pin.on")).to_have_text("★")
        self.page.reload()
        expect(self.page.locator(".tile .row")).to_have_count(2)
        expect(self.page.locator(".tile").first).to_have_attribute("data-name", "beta")
        expect(self.tile("beta").locator(".pin.on")).to_be_visible()

    def test_folder_picker_opens_another_folder(self):
        self.open()
        self.page.locator("#root").click()
        self.page.locator("#popover .pop-filter").fill(str(self.other))
        self.page.locator("#goRoot").click()

        expect(self.page.locator(".tile")).to_have_count(1)
        expect(self.tile("gamma")).to_be_visible()
        expect(self.page.locator("#root")).to_contain_text("1 repos")

    def test_more_menu_updates_main_without_leaving_a_dirty_branch(self):
        alpha = self.fx.root / "alpha"
        git(alpha, "switch", "-q", "-c", "feat/y")
        (alpha / "README.md").write_bytes(b"work in progress\n")
        self.open()
        self.tile("alpha").locator('[data-act="more"]').click()
        self.page.locator('#popover [data-op="update_default"]').click()

        expect(self.tile("alpha").locator(".result.ok")).to_contain_text("main updated: 2 new commit(s)")
        expect(self.tile("alpha").locator(".branch.other")).to_contain_text("feat/y")
        self.assertEqual(git(alpha, "rev-parse", "main"), git(alpha, "rev-parse", "origin/main"))

    def test_prune_previews_deletes_only_ticked_branches_and_undoes(self):
        alpha = self.fx.root / "alpha"
        git(alpha, "branch", "done")
        git(alpha, "branch", "keep")
        self.fx.gone_branch(alpha, "squashed")
        squashed = git(alpha, "rev-parse", "squashed")
        self.open()
        self.tile("alpha").locator('[data-act="more"]').click()
        self.page.locator("#popover [data-prune]").click()

        dialog = self.page.locator("#prune")
        expect(dialog.locator(".prow")).to_have_count(3)
        expect(dialog.locator(".prow", has_text="squashed")).to_contain_text("remote deleted")
        expect(dialog.locator(".prow", has_text="squashed")).to_contain_text("1 commit(s) not on main")
        dialog.locator('.pchk[data-branch="keep"]').uncheck()
        expect(dialog.locator("#pruneGo")).to_have_text("Delete 2 branches")
        dialog.locator("#pruneGo").click()

        expect(dialog).to_be_hidden()
        expect(self.tile("alpha").locator(".result.ok")).to_contain_text("deleted 2: done, squashed")
        self.assertEqual(git(alpha, "branch", "--format=%(refname:short)").split(), ["keep", "main"])

        self.page.locator("#log > summary").click()
        self.page.locator("#logList [data-undo]").click()
        expect(self.page.locator("#logList li.ok").first).to_contain_text("restored 2: done, squashed")
        expect(self.page.locator("#logList [data-undo]")).to_be_disabled()
        self.assertEqual(git(alpha, "rev-parse", "squashed"), squashed)

    def test_tiles_follow_changes_made_outside_the_app(self):
        self.open()
        self.tile("alpha").evaluate("tile => { tile.dataset.untouched = 'yes'; }")
        beta = self.fx.root / "beta"
        git(beta, "commit", "-q", "-am", "committed in a terminal")

        expect(self.tile("beta").locator(".badge.dirty")).to_have_count(0, timeout=10000)
        expect(self.tile("beta")).to_contain_text("committed in a terminal")
        expect(self.tile("alpha")).to_have_attribute("data-untouched", "yes")

        self.fx.local_repo("delta")
        expect(self.page.locator(".tile .row")).to_have_count(3, timeout=10000)
        expect(self.page.locator("#root")).to_contain_text("3 repos")

    def test_more_menu_opens_the_repo_with_an_installed_tool(self):
        self.open()
        self.tile("beta").locator('[data-act="more"]').click()
        self.page.locator('#popover [data-op="open_tool"]').click()
        expect(self.page.locator("#logList li.ok")).to_contain_text("opened in Tool")
        self.assertEqual(self.launched, [["tool", str(self.fx.root / "beta")]])

    def test_runs_your_command_on_a_selection_after_asking(self):
        self.open()
        self.page.locator("#selAll").check()
        self.page.locator('#bulk [data-bulk="more"]').click()
        self.page.locator('#popover [data-op="cmd_check"]').click()

        expect(self.tile("alpha").locator(".result.ok")).to_contain_text("Check: exit 0 after")
        expect(self.tile("beta").locator(".result.error")).to_contain_text("Check: failed: exit 1 after")
        self.assertEqual(self.dialogs, ["Run Check on 2 repo(s)?\n\nalpha\nbeta"])
        self.page.locator("#log > summary").click()
        beta_entry = self.page.locator("#logList li.error", has_text="beta")
        beta_entry.locator("summary").click()
        expect(beta_entry.locator("pre")).to_have_text("checked beta")

    def test_tickets_view_groups_branches_switches_and_selects(self):
        alpha, beta = self.fx.root / "alpha", self.fx.root / "beta"
        git(alpha, "branch", "feat/OFF-12-login")
        git(beta, "switch", "-q", "-c", "fix/OFF-12-api")
        git(beta, "branch", "feat/OFF-7")
        self.open()
        self.page.keyboard.press("t")

        rows = self.page.locator("table.tickets tbody tr")
        expect(rows).to_have_count(2)
        off12 = self.page.locator('tr[data-ticket="OFF-12"]')
        expect(off12).to_contain_text("2 repo(s)")
        expect(off12.locator(".trepo", has_text="beta")).to_contain_text("● ⎇ fix/OFF-12-api")
        expect(off12.locator(".trepo", has_text="beta")).to_contain_text("± uncommitted")
        expect(off12.locator(".trepo", has_text="alpha")).to_contain_text("not pushed")

        self.page.locator("#q").fill("off-7")
        expect(rows).to_have_count(1)
        self.page.locator("#q").fill("")

        off12.locator("[data-tswitch]").click()
        expect(off12.locator("[data-tswitch]")).to_have_text("All on it")
        expect(off12.locator(".trepo", has_text="alpha")).to_contain_text("● ⎇ feat/OFF-12-login")
        self.assertEqual(git(alpha, "branch", "--show-current"), "feat/OFF-12-login")

        off12.locator("[data-tselect]").click()
        expect(self.page.locator("#tickets")).to_be_hidden()
        expect(self.page.locator(".tile.selected")).to_have_count(2)
        expect(self.page.locator('.chip.on[data-filter="selected"]')).to_be_visible()

    def test_standup_digest_shows_my_commits_and_what_a_pull_brought_in(self):
        alpha = self.fx.root / "alpha"
        git(alpha, "config", "user.email", "test@example.com")
        git(alpha, "switch", "-q", "-c", "feat/mine")
        self.fx.commit(alpha, "my morning work")
        git(alpha, "switch", "-q", "main")
        self.context.grant_permissions(["clipboard-read", "clipboard-write"])
        self.open()
        self.tile("alpha").locator('[data-op="pull"]').click()
        expect(self.tile("alpha").locator(".result.ok")).to_contain_text("pulled main")
        self.page.keyboard.press("d")

        dialog = self.page.locator("#digest")
        expect(dialog).to_be_visible()
        expect(dialog.locator(".dsection").first).to_contain_text("my morning work")
        expect(dialog.locator(".dsection").first).to_contain_text("No git user.email set in: beta")
        pulled = dialog.locator(".dsection").nth(1)
        expect(pulled).to_contain_text("alpha ⎇ main · 2 commit(s)")
        expect(pulled.locator(".drow")).to_have_count(2)

        dialog.locator("#digestCopy").click()
        expect(dialog.locator("#digestCopy")).to_have_text("Copied ✓")
        text = self.page.evaluate("navigator.clipboard.readText()")
        self.assertIn("alpha\n- my morning work (feat/mine)", text)
        self.assertIn("Pulled in:\nalpha (main): 2 commit(s)", text)


if __name__ == "__main__":
    unittest.main()

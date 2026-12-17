import subprocess
import unittest
from pathlib import Path

from helpers import git  # noqa: F401  (also isolates git config)
from rcc.gitcmd import Git, GitResult


class FakeRunner:
    def __init__(self, returncode=0, stdout=b"", stderr=b"", raises=None):
        self.result = subprocess.CompletedProcess([], returncode, stdout, stderr)
        self.raises = raises
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if self.raises:
            raise self.raises
        return self.result


class TestGitResult(unittest.TestCase):
    def test_ok_and_combined_output(self):
        result = GitResult(0, "out", "err")
        self.assertTrue(result.ok)
        self.assertEqual(result.output, "out\nerr")

    def test_error_line_prefers_stderr_first_line(self):
        self.assertEqual(GitResult(1, "out", "fatal: boom\nmore").error_line, "fatal: boom")
        self.assertEqual(GitResult(1, "only stdout", "").error_line, "only stdout")
        self.assertEqual(GitResult(128).error_line, "git exited 128")


class TestGit(unittest.TestCase):
    def test_runs_git_in_repo_and_strips_output(self):
        runner = FakeRunner(0, b" hello \n", b" warn \n")
        result = Git(runner=runner).run(Path("/repo"), "status")
        self.assertEqual(result, GitResult(0, "hello", "warn"))
        cmd, kwargs = runner.calls[0]
        self.assertEqual(cmd, ["git", "-C", str(Path("/repo")), "status"])
        self.assertNotIn("text", kwargs)  # text mode would rewrite CRLF before Git sees it

    def test_output_is_decoded_as_utf8_with_lf_newlines(self):
        result = Git(runner=FakeRunner(0, "caf\u00e9\r\nline\rend\n".encode() + b"\xff", b"warn\r\nmore")).run(Path("."), "log")
        self.assertEqual(result, GitResult(0, "caf\u00e9\nline\nend\n\ufffd", "warn\nmore"))

    def test_raw_keeps_stdout_untouched(self):
        result = Git(runner=FakeRunner(0, b" M a.txt\0", b" warn \n")).run(Path("."), "status", raw=True)
        self.assertEqual(result, GitResult(0, " M a.txt\0", "warn"))

    def test_raw_keeps_windows_line_endings(self):
        result = Git(runner=FakeRunner(0, b"+a\r\n \r\n")).run(Path("."), "diff", raw=True)
        self.assertEqual(result.out, "+a\r\n \r\n")

    def test_never_prompts_for_credentials(self):
        runner = FakeRunner()
        Git(runner=runner).run(Path("."), "fetch")
        env = runner.calls[0][1]["env"]
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertIn("BatchMode=yes", env["GIT_SSH_COMMAND"])

    def test_timeout_becomes_a_result(self):
        runner = FakeRunner(raises=subprocess.TimeoutExpired("git", 5))
        result = Git(runner=runner, timeout=5).run(Path("."), "fetch")
        self.assertEqual(result, GitResult(124, "", "timed out after 5s"))

    def test_ssh_hostname_uses_the_hostname_line_of_ssh_g(self):
        runner = FakeRunner(0, "user git\nhostname github.com\nport 22\n")
        self.assertEqual(Git(runner=runner).ssh_hostname("github-personal"), "github.com")
        self.assertEqual(runner.calls[0][0], ["ssh", "-G", "--", "github-personal"])
        self.assertEqual(runner.calls[0][1]["timeout"], Git.SSH_TIMEOUT)

    def test_ssh_hostname_is_asked_once_per_host(self):
        runner = FakeRunner(0, "hostname github.com\n")
        git_ = Git(runner=runner)
        for _ in range(3):
            git_.ssh_hostname("alias")
        git_.ssh_hostname("other")
        self.assertEqual(len(runner.calls), 2)

    def test_ssh_hostname_is_none_when_ssh_is_missing_slow_or_unhelpful(self):
        broken = {
            "missing": FakeRunner(raises=FileNotFoundError("ssh")),
            "timeout": FakeRunner(raises=subprocess.TimeoutExpired("ssh", 5)),
            "failed": FakeRunner(255, "hostname github.com\n", "boom"),
            "no hostname line": FakeRunner(0, "user git\nport 22\n"),
            "empty hostname": FakeRunner(0, "hostname \n"),
        }
        for label, runner in broken.items():
            with self.subTest(label):
                self.assertIsNone(Git(runner=runner).ssh_hostname("alias"))

    def test_ssh_hostname_never_passes_an_option_to_ssh(self):
        runner = FakeRunner(0, "hostname evil\n")
        self.assertIsNone(Git(runner=runner).ssh_hostname("-oProxyCommand=evil"))
        self.assertEqual(runner.calls, [])

    def test_succeeds_against_real_git(self):
        self.assertTrue(Git().succeeds(Path("."), "--version"))
        self.assertFalse(Git().succeeds(Path("."), "no-such-command"))


if __name__ == "__main__":
    unittest.main()

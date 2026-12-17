import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import GitTestCase
from rcc.commands import (
    DEFAULT_TIMEOUT,
    NOT_STARTED_EXIT_CODE,
    TIMEOUT_EXIT_CODE,
    Command,
    CommandRegistry,
    CommandResult,
    CommandRunner,
    kill_tree,
)
from rcc.operations import Operations

PY = sys.executable


def python(code, timeout=DEFAULT_TIMEOUT, cid="py"):
    return Command(cid, "Python", (PY, "-c", code), timeout)


class TestCommand(unittest.TestCase):
    def test_from_spec_defaults(self):
        command = Command.from_spec({"id": "test", "cmd": ["./gradlew", "test"]})
        self.assertEqual(command, Command("test", "test", ("./gradlew", "test"), DEFAULT_TIMEOUT))
        self.assertEqual(command.public(), {"id": "test", "label": "test"})

    def test_from_spec_full(self):
        command = Command.from_spec({"id": "lint_js", "label": " ESLint ", "cmd": ["npx", "eslint", "."], "timeout": 60})
        self.assertEqual((command.label, command.timeout), ("ESLint", 60))

    def test_command_substitutes_path(self):
        command = Command("c", "C", ("tool", "--dir={path}"))
        self.assertEqual(command.command_for(Path("/r")), ["tool", f"--dir={Path('/r')}"])

    def test_rejects_bad_specs(self):
        bad = [
            "test",
            {"cmd": ["x"]},
            {"id": "has space", "cmd": ["x"]},
            {"id": "-dash", "cmd": ["x"]},
            {"id": "x" * 41, "cmd": ["x"]},
            {"id": "t", "cmd": "make test"},
            {"id": "t", "cmd": []},
            {"id": "t", "cmd": ["make", ""]},
            {"id": "t", "cmd": ["make", 1]},
            {"id": "t", "cmd": ["make"], "label": ""},
            {"id": "t", "cmd": ["make"], "label": 3},
            {"id": "t", "cmd": ["make"], "timeout": 0},
            {"id": "t", "cmd": ["make"], "timeout": 3601},
            {"id": "t", "cmd": ["make"], "timeout": "60"},
            {"id": "t", "cmd": ["make"], "timeout": True},
        ]
        for spec in bad:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                Command.from_spec(spec)


class TestCommandRegistry(unittest.TestCase):
    def load(self, config=None):
        warnings = []
        with tempfile.TemporaryDirectory() as folder:
            config_file = Path(folder) / "config.json"
            if config is not None:
                config_file.write_text(config if isinstance(config, str) else json.dumps(config))
            registry = CommandRegistry.load(config_file, warnings.append)
        return registry, warnings

    def test_no_file_or_no_commands(self):
        for config in (None, {}, {"openers": []}):
            with self.subTest(config=config):
                registry, warnings = self.load(config)
                self.assertEqual((len(registry), warnings), (0, []))

    def test_loads_commands_in_order(self):
        registry, warnings = self.load({"commands": [
            {"id": "test", "label": "Tests", "cmd": ["make", "test"]},
            {"id": "lint", "cmd": ["make", "lint"], "timeout": 30},
        ]})
        self.assertEqual(warnings, [])
        self.assertEqual(registry.public(), [{"id": "test", "label": "Tests"}, {"id": "lint", "label": "lint"}])
        self.assertEqual(registry.get("lint").timeout, 30)
        self.assertIsNone(registry.get("missing"))

    def test_bad_entries_are_skipped_with_a_warning(self):
        registry, warnings = self.load({"commands": [
            {"id": "ok", "cmd": ["true"]}, {"id": "bad id", "cmd": ["true"]}, {"id": "ok", "cmd": ["false"]}]})
        self.assertEqual([c.cmd for c in registry], [("true",)])
        self.assertEqual(len(warnings), 2)
        self.assertIn("invalid id", warnings[0])
        self.assertIn("duplicate id 'ok'", warnings[1])

    def test_unreadable_config_is_ignored_with_a_warning(self):
        for config in ("{not json", "[]", {"commands": {"id": "x"}}):
            with self.subTest(config=config):
                registry, warnings = self.load(config)
                self.assertEqual(len(registry), 0)
                self.assertIn("warning: ignoring commands", warnings[0])

    def test_default_config_file(self):
        with mock.patch("rcc.commands.default_config_file", return_value=Path("/nonexistent/rcc.json")):
            self.assertEqual(len(CommandRegistry.load()), 0)


class TestCommandRunner(unittest.TestCase):
    """Runs real processes."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name).resolve()

    def tearDown(self):
        self._tmp.cleanup()

    def test_runs_in_the_folder_and_captures_both_streams(self):
        code = "import os, sys; print(os.getcwd(), flush=True); sys.stderr.write('warn\\r\\n'); sys.exit(3)"
        result = CommandRunner().run(python(code), self.folder)
        self.assertEqual(result.code, 3)
        self.assertFalse(result.ok)
        self.assertEqual(Path(result.output.splitlines()[0]).resolve(), self.folder)
        self.assertEqual(result.output.splitlines()[1], "warn")

    def test_success(self):
        result = CommandRunner().run(python("print('fine')"), self.folder)
        self.assertEqual((result.ok, result.output, result.timed_out), (True, "fine", False))

    def test_gets_no_input(self):
        result = CommandRunner().run(python("import sys; print(repr(sys.stdin.read()))"), self.folder)
        self.assertEqual(result.output, "''")

    def test_missing_program(self):
        command = Command("x", "X", ("rcc-no-such-program-here",))
        result = CommandRunner().run(command, self.folder)
        self.assertEqual(result.code, NOT_STARTED_EXIT_CODE)
        self.assertIn("could not start rcc-no-such-program-here", result.output)

    def test_timeout_kills_the_command_and_its_children(self):
        child = f"import subprocess, time; subprocess.Popen([{PY!r}, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
        started = time.monotonic()
        result = CommandRunner().run(python(f"print('started', flush=True); {child}", timeout=1), self.folder)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual((result.code, result.timed_out, result.ok), (TIMEOUT_EXIT_CODE, True, False))
        self.assertEqual(result.output, "started")

    def test_long_output_keeps_the_end(self):
        result = CommandRunner(max_output=10).run(python("print('a' * 20 + 'END')"), self.folder)
        self.assertEqual(result.output, "[first 13 characters cut]\naaaaaaaEND")

    def test_reports_duration(self):
        ticks = iter([10.0, 14.5])
        result = CommandRunner(clock=lambda: next(ticks)).run(python("pass"), self.folder)
        self.assertEqual(result.seconds, 4.5)


class TestKillTree(unittest.TestCase):
    def test_windows_uses_taskkill(self):
        runner = mock.Mock()
        kill_tree(mock.Mock(pid=42), os_name="nt", runner=runner)
        self.assertEqual(runner.call_args.args[0], ["taskkill", "/F", "/T", "/PID", "42"])

    @unittest.skipIf(sys.platform == "win32", "process groups are POSIX")
    def test_posix_kills_the_process_group(self):
        with mock.patch("rcc.commands.os.killpg") as killpg:
            kill_tree(mock.Mock(pid=42), os_name="posix")
        killpg.assert_called_once()
        self.assertEqual(killpg.call_args.args[0], 42)


class TestRunCommandOperation(GitTestCase):
    def setUp(self):
        super().setUp()
        self.path = self.fx.remote_repo("svc")
        self.repo = self.repository(self.path)

    def ops(self, *commands, runner=None):
        return Operations(commands=CommandRegistry(commands), command_runner=runner)

    def test_listed_and_looked_up_by_id(self):
        ops = self.ops(python("print('hi')", cid="hello"))
        self.assertIn("cmd_hello", ops.names())
        result = ops.lookup("cmd_hello")(self.repo, {"cmd": ["rm", "-rf", "/"]})
        self.assertEqual((result.result, result.output), ("ok", "hi"))
        self.assertRegex(result.message, r"^exit 0 after \d+s$")

    def test_unknown_command(self):
        for name in ("cmd_missing", "cmd_"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.ops(python("pass")).lookup(name)

    def test_runs_in_the_repo(self):
        result = self.ops().run_command(self.repo, python("import os; print(sorted(os.listdir('.')))"))
        self.assertIn("README.md", result.output)

    def test_failure_and_timeout_messages(self):
        runner = mock.Mock()
        ops = self.ops(runner=runner)
        runner.run.return_value = CommandResult(2, "boom", 3.4)
        result = ops.run_command(self.repo, python("", timeout=9))
        self.assertEqual((result.result, result.message, result.output), ("error", "failed: exit 2 after 3s", "boom"))
        runner.run.return_value = CommandResult(TIMEOUT_EXIT_CODE, "partial", 9.0, timed_out=True)
        result = ops.run_command(self.repo, python("", timeout=9))
        self.assertEqual((result.result, result.message), ("error", "timed out after 9s"))


if __name__ == "__main__":
    unittest.main()

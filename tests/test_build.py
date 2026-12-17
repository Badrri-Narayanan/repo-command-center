"""The single-file release: build rcc.pyz, then run it from another folder, as a downloaded copy would be."""
import http.client
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import Fixture
from rcc import __version__

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import build_pyz  # noqa: E402

TIMEOUT = 30


class TestSingleFileBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name).resolve()
        cls.pyz = build_pyz.build(cls.base / "dist" / "rcc.pyz")
        cls.fx = Fixture(cls.base / "work")
        cls.fx.remote_repo("svc")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def run_pyz(self, *args):
        return subprocess.run([sys.executable, str(self.pyz), *args], capture_output=True, text=True,
                              cwd=str(self.base), timeout=TIMEOUT)

    def test_holds_the_package_and_the_page_and_nothing_else(self):
        names = zipfile.ZipFile(self.pyz).namelist()
        for expected in ("__main__.py", "rcc/cli.py", "rcc/ui/index.html", "rcc/ui/static/js/main.js",
                         "rcc/ui/static/css/app.css"):
            self.assertIn(expected, names)
        self.assertFalse([n for n in names if "__pycache__" in n or n.startswith("tests") or n.endswith(".pyc")])
        self.assertTrue(self.pyz.read_bytes().startswith(b"#!/usr/bin/env python3\n"))

    def test_version_and_exit_codes(self):
        done = self.run_pyz("--version")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, f"rcc {__version__}"))
        done = self.run_pyz("status", str(self.fx.root), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('"name": "svc"', done.stdout)
        self.assertEqual(self.run_pyz("status", str(self.base / "missing")).returncode, 1)

    def test_serves_the_dashboard_from_inside_the_file(self):
        server = subprocess.Popen([sys.executable, str(self.pyz), str(self.fx.root), "--no-browser", "--port", "0"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=str(self.base))
        self.addCleanup(server.stdout.close)
        self.addCleanup(server.wait, TIMEOUT)
        self.addCleanup(server.kill)
        port = int(re.search(r"http://127\.0\.0\.1:(\d+)/", server.stdout.readline()).group(1))
        page = self.get(port, "/")
        token = re.search(r'name="rcc-token" content="([^"]+)"', page).group(1)
        self.assertIn('src="static/js/main.js"', page)
        self.assertIn("export", self.get(port, "/static/js/model.js"))
        self.assertIn('"repos": ["svc"]', self.get(port, "/api/repos", {"X-RCC-Token": token}))

    def get(self, port, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
        try:
            conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
            response = conn.getresponse()
            self.assertEqual(response.status, 200, path)
            return response.read().decode()
        finally:
            conn.close()


class TestBuildScript(unittest.TestCase):
    def test_main_reports_the_size(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("builtins.print") as printed:
            self.assertEqual(build_pyz.main(["--output", str(Path(folder) / "x" / "rcc.pyz")]), 0)
        self.assertRegex(printed.call_args.args[0], r"^built .*rcc\.pyz \(\d+ KB\)$")


class TestModuleEntryPoint(unittest.TestCase):
    def test_python_dash_m_rcc_exits_with_mains_code(self):
        with mock.patch("rcc.cli.main", return_value=3), self.assertRaises(SystemExit) as stopped:
            runpy.run_module("rcc", run_name="__main__")
        self.assertEqual(stopped.exception.code, 3)

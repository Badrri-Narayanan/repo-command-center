import io
import json
import unittest
from unittest import mock

from helpers import GitTestCase, git
from rcc import cli
from rcc.explorer import Explorer
from rcc.gitcmd import Git
from rcc.mcp import LEGACY_VERSIONS, META, MODERN_VERSIONS, McpServer
from rcc.mcp_tools import RepoTools, Tool
from rcc.workspace import Workspace

MODERN_META = {"_meta": {META + "protocolVersion": "2026-07-28", META + "clientCapabilities": {},
                         META + "clientInfo": {"name": "test", "version": "1"}}}


class McpTestCase(GitTestCase):
    """`api` is one commit behind and has a remote-only branch feat/OFF-12; `web` has an uncommitted change."""

    def setUp(self):
        super().setUp()
        self.api = self.fx.remote_repo("api")
        self.web = self.fx.remote_repo("web")
        self.fx.push_branch("api", "feat/OFF-12")
        self.fx.push_upstream("api")
        git(self.api, "fetch", "-q")
        (self.web / "README.md").write_text("changed\n")
        self.workspace = Workspace(self.fx.root, 1, Git())

    def server(self, allow_write=False) -> McpServer:
        return McpServer(RepoTools(self.workspace, allow_write=allow_write, clock=lambda: 0))

    @staticmethod
    def request(method, params=None, request_id=1) -> dict:
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        return message if params is None else {**message, "params": params}

    def legacy(self, allow_write=False) -> McpServer:
        server = self.server(allow_write)
        server.handle(self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}}))
        return server

    def call(self, server, name, arguments=None) -> dict:
        params = {"name": name} if arguments is None else {"name": name, "arguments": arguments}
        return server.handle(self.request("tools/call", params))["result"]


class TestProtocol(McpTestCase):
    def test_legacy_handshake_echoes_a_known_version_and_offers_the_latest_otherwise(self):
        server = self.server()
        result = server.handle(self.request("initialize", {"protocolVersion": "2025-06-18"}))["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(result["serverInfo"]["name"], "repo-command-center")
        self.assertIn("read-only", result["instructions"])
        result = server.handle(self.request("initialize", {"protocolVersion": "1.0.0"}))["result"]
        self.assertEqual(result["protocolVersion"], LEGACY_VERSIONS[0])
        self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        tools = server.handle(self.request("tools/list"))["result"]
        self.assertNotIn("resultType", tools)
        self.assertEqual([t["name"] for t in tools["tools"]], ["list_repos", "repo_status", "list_branches", "log", "changes"])

    def test_modern_requests_carry_their_version_and_get_complete_results(self):
        server = self.server()
        found = server.handle(self.request("server/discover", MODERN_META))["result"]
        self.assertEqual(found["resultType"], "complete")
        self.assertEqual(found["supportedVersions"], [*MODERN_VERSIONS, *LEGACY_VERSIONS])
        self.assertEqual(found["_meta"][META + "serverInfo"]["title"], "Repo Command Center")
        listed = server.handle(self.request("tools/list", MODERN_META))["result"]
        self.assertEqual((listed["resultType"], len(listed["tools"])), ("complete", 5))
        called = server.handle(self.request("tools/call", {**MODERN_META, "name": "repo_status",
                                                           "arguments": {"repo": "api"}}))["result"]
        self.assertEqual((called["resultType"], called["structuredContent"]["behind"]), ("complete", 1))

    def test_version_errors(self):
        server = self.server()
        missing = server.handle(self.request("tools/list"))["error"]
        self.assertEqual(missing["code"], -32602)
        self.assertIn("protocolVersion", missing["message"])
        old = {"_meta": {META + "protocolVersion": "1900-01-01", META + "clientCapabilities": {}}}
        unsupported = server.handle(self.request("server/discover", old))["error"]
        self.assertEqual(unsupported, {"code": -32022, "message": "Unsupported protocol version", "data": {
            "supported": [*MODERN_VERSIONS, *LEGACY_VERSIONS], "requested": "1900-01-01"}})
        no_caps = {"_meta": {META + "protocolVersion": "2026-07-28"}}
        self.assertIn("clientCapabilities", server.handle(self.request("tools/list", no_caps))["error"]["message"])
        self.assertEqual(server.handle(self.request("tools/list", {"_meta": "junk"}))["error"]["code"], -32602)

    def test_ping_works_before_anything_else(self):
        self.assertEqual(self.server().handle(self.request("ping", request_id="abc")),
                         {"jsonrpc": "2.0", "id": "abc", "result": {}})

    def test_malformed_messages(self):
        server = self.legacy()
        self.assertEqual(server.handle_line("{nope")["error"]["code"], -32700)
        self.assertEqual(server.handle([1, 2])["error"]["code"], -32600)
        self.assertEqual(server.handle({"jsonrpc": "1.0", "id": 1, "method": "ping"})["error"]["code"], -32600)
        self.assertEqual(server.handle({"jsonrpc": "2.0", "id": 1, "method": 5})["error"]["code"], -32600)
        self.assertEqual(server.handle(self.request("ping", [1]))["error"]["code"], -32602)
        self.assertEqual(server.handle(self.request("resources/list"))["error"]["code"], -32601)
        self.assertIsNone(server.handle({"jsonrpc": "2.0", "id": 9, "result": {}}))
        self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}))

    def test_bad_tool_calls(self):
        server = self.legacy()
        unknown = server.handle(self.request("tools/call", {"name": "rm_rf"}))["error"]
        self.assertEqual(unknown, {"code": -32602, "message": "Unknown tool: rm_rf"})
        write = server.handle(self.request("tools/call", {"name": "pull", "arguments": {"repos": ["api"]}}))["error"]
        self.assertIn("--allow-write", write["message"])
        self.assertEqual(server.handle(self.request("tools/call", {"name": 3}))["error"]["code"], -32602)
        bad_args = server.handle(self.request("tools/call", {"name": "changes", "arguments": ["api"]}))["error"]
        self.assertEqual(bad_args["message"], "arguments must be an object")

    def test_tool_failures_are_results_the_agent_can_read(self):
        server = self.legacy()
        failed = self.call(server, "repo_status", {"repo": "nope"})
        self.assertTrue(failed["isError"])
        self.assertIn("unknown repo: nope", failed["content"][0]["text"])
        with mock.patch.object(Explorer, "changes", side_effect=RuntimeError("index locked")):
            crashed = self.call(server, "changes", {"repo": "api"})
        self.assertEqual((crashed["isError"], crashed["content"][0]["text"]), (True, "RuntimeError: index locked"))

    def test_results_carry_text_and_structured_content(self):
        result = self.call(self.legacy(), "changes", {"repo": "web"})
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        self.assertEqual(result["structuredContent"]["files"], [{"path": "README.md", "x": " ", "y": "M"}])

    def test_serve_answers_line_by_line_until_input_ends(self):
        lines = [json.dumps(self.request("initialize", {"protocolVersion": "2025-11-25"})) + "\n", "\n",
                 json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n",
                 json.dumps(self.request("tools/call", {"name": "repo_status", "arguments": {"repo": "web"}}, 2)) + "\n"]
        out, log = io.StringIO(), io.StringIO()
        self.server().serve(lines, out, log)
        responses = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in responses], [1, 2])
        self.assertEqual(responses[1]["result"]["structuredContent"]["unstaged"], 1)
        self.assertIn("input closed", log.getvalue())


class TestReadTools(McpTestCase):
    def test_list_repos_filters_like_the_dashboard(self):
        server = self.legacy()

        def names(args):
            return [r["name"] for r in self.call(server, "list_repos", args)["structuredContent"]["repos"]]

        self.assertEqual(names(None), ["api", "web"])
        self.assertEqual(names({"filters": ["behind"]}), ["api"])
        self.assertEqual(names({"filters": ["dirty"], "name": "w*"}), ["web"])
        git(self.api, "checkout", "-q", "feat/OFF-12")
        self.assertEqual(names({"search": "off-12"}), ["api"])
        self.assertTrue(self.call(server, "list_repos", {"filters": ["shiny"]})["isError"])
        self.assertTrue(self.call(server, "list_repos", {"filters": "behind"})["isError"])
        self.assertTrue(self.call(server, "list_repos", {"name": 7})["isError"])

    def test_branches_log_and_changes(self):
        server = self.legacy()
        branches = self.call(server, "list_branches", {"repo": "api"})["structuredContent"]
        self.assertIn("feat/OFF-12", [b["name"] for b in branches["branches"]])
        incoming = self.call(server, "log", {"repo": "api", "range": "incoming", "limit": 5})["structuredContent"]
        self.assertEqual([c["subject"] for c in incoming["commits"]], ["upstream 0"])
        self.assertEqual(len(self.call(server, "log", {"repo": "api"})["structuredContent"]["commits"]), 1)
        for bad in ({"repo": "api", "limit": 0}, {"repo": "api", "limit": True}, {"repo": "api", "range": "nope"},
                    {"repo": ""}, {}):
            with self.subTest(bad=bad):
                self.assertTrue(self.call(server, "log", bad)["isError"])

    def test_tool_specs_are_valid_schemas_with_hints(self):
        specs = {s["name"]: s for s in RepoTools(self.workspace, allow_write=True).specs()}
        self.assertNotIn("required", specs["list_repos"]["inputSchema"])
        self.assertEqual(specs["log"]["inputSchema"]["required"], ["repo"])
        self.assertFalse(specs["log"]["inputSchema"]["additionalProperties"])
        self.assertTrue(specs["changes"]["annotations"]["readOnlyHint"])
        self.assertEqual(specs["switch"]["annotations"],
                         {"title": "Switch branch", "readOnlyHint": False, "destructiveHint": False,
                          "idempotentHint": True, "openWorldHint": True})
        self.assertEqual(Tool("t", "T", "d", {}, dict).spec()["annotations"]["readOnlyHint"], True)


class TestWriteTools(McpTestCase):
    def test_only_offered_with_allow_write(self):
        names = [t["name"] for t in RepoTools(self.workspace, allow_write=True).specs()]
        self.assertEqual(names[-4:], ["fetch", "pull", "sync", "switch"])
        self.assertIn("are enabled", RepoTools(self.workspace, allow_write=True).instructions())

    def test_pull_fetch_and_sync_report_per_repo(self):
        server = self.legacy(allow_write=True)
        pulled = self.call(server, "pull", {"repos": ["api", "api"]})["structuredContent"]
        self.assertEqual(pulled["summary"], {"ok": 1, "skipped": 0, "error": 0})
        self.assertEqual(pulled["results"][0]["repo"], "api")
        self.assertEqual(git(self.api, "rev-list", "--count", "HEAD..@{u}"), "0")
        self.assertEqual(self.call(server, "fetch", {"repos": ["web"]})["structuredContent"]["summary"]["ok"], 1)
        synced = self.call(server, "sync", {"repos": ["web"]})["structuredContent"]["results"][0]
        self.assertEqual(synced["result"], "ok")

    def test_switch_moves_clean_repos_and_skips_the_rest(self):
        server = self.legacy(allow_write=True)
        switched = self.call(server, "switch", {"repos": ["api", "web"], "branch": "feat/OFF-12"})["structuredContent"]
        self.assertEqual([r["result"] for r in switched["results"]], ["ok", "skipped"])
        self.assertEqual(git(self.api, "branch", "--show-current"), "feat/OFF-12")
        self.assertTrue(self.call(server, "switch", {"repos": ["api"]})["isError"])

    def test_bad_repo_lists_change_nothing(self):
        server = self.legacy(allow_write=True)
        for args in ({"repos": []}, {"repos": "api"}, {"repos": ["api", "ghost"]}):
            with self.subTest(args=args):
                self.assertTrue(self.call(server, "pull", args)["isError"])
        self.assertEqual(git(self.api, "rev-list", "--count", "HEAD..@{u}"), "1")


class TestMcpCommand(McpTestCase):
    def run_mcp(self, *extra, stdin_text=""):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["mcp", str(self.fx.root), *extra], stdin=io.StringIO(stdin_text), out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def test_banner_goes_to_stderr_and_only_messages_to_stdout(self):
        request = json.dumps(self.request("initialize", {"protocolVersion": "2025-11-25"}))
        code, out, err = self.run_mcp("--allow-write", stdin_text=request + "\n")
        self.assertEqual(code, 0)
        self.assertIn("2 repos, depth 1), read-write", err)
        self.assertEqual(json.loads(out)["result"]["protocolVersion"], "2025-11-25")

    def test_reads_utf8_stdin_and_writes_utf8_whatever_the_locale(self):
        stdin = mock.Mock(buffer=io.BytesIO(b'{"jsonrpc":"2.0","id":"\xc3\xa9","method":"ping"}\n'))
        out_bytes, err_bytes = io.BytesIO(), io.BytesIO()
        out = io.TextIOWrapper(out_bytes, encoding="ascii")
        err = io.TextIOWrapper(err_bytes, encoding="ascii")
        with mock.patch("sys.stdin", stdin):
            cli.main(["mcp", str(self.fx.root)], out=out, err=err)
        out.flush()
        self.assertEqual(json.loads(out_bytes.getvalue().decode()), {"jsonrpc": "2.0", "id": "é", "result": {}})
        self.assertIn("read-only", err_bytes.getvalue().decode())

    def test_uses_the_real_streams_by_default(self):
        stdin = mock.Mock(buffer=io.BytesIO(b""))
        with mock.patch("sys.stdin", stdin), mock.patch("sys.stdout", io.StringIO()) as out, \
                mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(cli.main(["mcp", str(self.fx.root)]), 0)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("input closed", err.getvalue())


if __name__ == "__main__":
    unittest.main()

"""A Model Context Protocol server over stdio, so an AI agent can ask about and act on the repos.

Speaks both protocol eras. 2026-07-28: no handshake; every request names its version in params._meta, and
server/discover describes the server. 2025-11-25 and earlier: an initialize handshake fixes the version for the
session. stdout carries only JSON-RPC messages, one per line; anything else goes to stderr.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Optional, TextIO

from . import __version__
from .bulk import describe
from .mcp_tools import WRITE_TOOLS, RepoTools

MODERN_VERSIONS = ("2026-07-28",)
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
META = "io.modelcontextprotocol/"
SERVER_INFO = {"name": "repo-command-center", "title": "Repo Command Center", "version": __version__}
CAPABILITIES = {"tools": {"listChanged": False}}

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
UNSUPPORTED_VERSION = -32022


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data

    def to_dict(self) -> dict:
        error = {"code": self.code, "message": self.message}
        return error if self.data is None else {**error, "data": self.data}


class McpServer:
    def __init__(self, tools: RepoTools):
        self.tools = tools
        self.legacy_version: Optional[str] = None  # set by an initialize handshake

    def serve(self, lines: Iterable[str], out: TextIO, log: TextIO):
        """Answers each request line in turn and returns when input ends, as the client closing stdin asks."""
        for line in lines:
            if line.strip():
                response = self.handle_line(line)
                if response is not None:
                    out.write(json.dumps(response) + "\n")  # json.dumps escapes newlines, so one message per line
                    out.flush()
        log.write("rcc mcp: input closed, exiting\n")

    def handle_line(self, line: str) -> Optional[dict]:
        try:
            message = json.loads(line)
        except ValueError:
            return _error(None, RpcError(PARSE_ERROR, "Parse error"))
        return self.handle(message)

    def handle(self, message: Any) -> Optional[dict]:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, RpcError(INVALID_REQUEST, "Invalid Request"))
        if "method" not in message:
            return None  # a response to a request; this server sends none
        if "id" not in message:
            return None  # notifications (initialized, cancelled, …) need no answer, and every call here is short
        request_id = message["id"]
        try:
            if not isinstance(message["method"], str):
                raise RpcError(INVALID_REQUEST, "Invalid Request")
            params = message.get("params") or {}
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            return {"jsonrpc": "2.0", "id": request_id, "result": self.dispatch(message["method"], params)}
        except RpcError as e:
            return _error(request_id, e)

    def dispatch(self, method: str, params: dict) -> dict:
        if method == "initialize":
            return self.initialize(params)
        if method == "ping":
            return {}
        modern = self._is_modern(params)
        if method == "server/discover":
            result = self.discover()
        elif method == "tools/list":
            result = {"tools": self.tools.specs()}
        elif method == "tools/call":
            result = self.call_tool(params)
        else:
            raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
        return {"resultType": "complete", **result} if modern else result

    def initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        self.legacy_version = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
        return {"protocolVersion": self.legacy_version, "capabilities": CAPABILITIES, "serverInfo": SERVER_INFO,
                "instructions": self.tools.instructions()}

    def discover(self) -> dict:
        return {"supportedVersions": [*MODERN_VERSIONS, *LEGACY_VERSIONS], "capabilities": CAPABILITIES,
                "instructions": self.tools.instructions(), "_meta": {META + "serverInfo": SERVER_INFO}}

    def _is_modern(self, params: dict) -> bool:
        """A 2026-era request names its version in _meta; a legacy one relies on the earlier initialize."""
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        requested = meta.get(META + "protocolVersion")
        if requested is None:
            if self.legacy_version:
                return False
            raise RpcError(INVALID_PARAMS, f"missing _meta {META}protocolVersion (or call initialize first)")
        if requested not in MODERN_VERSIONS:
            raise RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version",
                           {"supported": [*MODERN_VERSIONS, *LEGACY_VERSIONS], "requested": requested})
        if not isinstance(meta.get(META + "clientCapabilities"), dict):
            raise RpcError(INVALID_PARAMS, f"missing _meta {META}clientCapabilities")
        return True

    def call_tool(self, params: dict) -> dict:
        name, arguments = params.get("name"), params.get("arguments") or {}
        tool = self.tools.get(name) if isinstance(name, str) else None
        if tool is None:
            hint = " (the server was started without --allow-write)" if name in WRITE_TOOLS else ""
            raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}{hint}")
        if not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "arguments must be an object")
        try:
            data = tool.run(arguments)
        except (ValueError, LookupError) as e:  # bad input, unknown repo: ToolInputError is a ValueError
            return _tool_error(str(e))
        except Exception as e:  # a git failure is the agent's to read, not a protocol error
            return _tool_error(describe(e))
        return {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data, "isError": False}


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _error(request_id: Any, error: RpcError) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": error.to_dict()}

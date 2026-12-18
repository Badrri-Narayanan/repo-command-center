"""HTTP layer: the application service, static assets and the request handler."""
from __future__ import annotations

import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, Iterator, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import __version__
from .explorer import Explorer
from .openers import OpenerRegistry
from .operations import Operations
from .repository import Repository
from .tickets import TicketSettings
from .workspace import Workspace

if TYPE_CHECKING:  # only for mypy: at run time this name moved between Python versions
    from importlib.abc import Traversable

JSON_TYPE = "application/json"
HTML_TYPE = "text/html; charset=utf-8"
LOCAL_HOSTS = ("127.0.0.1", "localhost")
# The UI builds its HTML with innerHTML, and a script injected through a hostile repo or branch name could run
# git operations with the page's token. Only the app's own files may run; data: is for the inline favicon.
CONTENT_SECURITY_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                           "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
SECURITY_HEADERS = (
    ("Content-Security-Policy", CONTENT_SECURITY_POLICY),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)


class NoFreePortError(RuntimeError):
    pass


def ui_files() -> Traversable:
    """The page and its assets, inside the rcc package: a folder in a checkout, or entries in rcc.pyz."""
    return resources.files("rcc").joinpath("ui")


class StaticAssets:
    """Serves the .js/.css files listed once at startup. A URL is only looked up in that list, never turned
    into a path, so nothing outside the folder can be reached. File contents are read on each request."""

    CONTENT_TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8"}

    def __init__(self, folder: Traversable, url_prefix: str = "/static/"):
        self.url_prefix = url_prefix
        self.files: Dict[str, Traversable] = dict(self._walk(folder, url_prefix))

    @classmethod
    def _walk(cls, folder: Traversable, prefix: str) -> Iterator[Tuple[str, Traversable]]:
        for entry in folder.iterdir():
            if entry.is_dir():
                yield from cls._walk(entry, f"{prefix}{entry.name}/")
            elif Path(entry.name).suffix in cls.CONTENT_TYPES:
                yield prefix + entry.name, entry

    def find(self, url_path: str) -> Optional[Tuple[bytes, str]]:
        entry = self.files.get(url_path)
        if entry is None:
            return None
        return entry.read_bytes(), self.CONTENT_TYPES[Path(entry.name).suffix]


class App:
    """Everything the HTTP API can do, independent of HTTP."""

    TOKEN_PLACEHOLDER = "__RCC_TOKEN__"

    def __init__(self, workspace: Workspace, operations: Operations, openers: OpenerRegistry,
                 ui: Optional[Traversable] = None, token: Optional[str] = None,
                 tickets: Optional[TicketSettings] = None):
        self.workspace = workspace
        self.operations = operations
        self.openers = openers
        self.token = token or secrets.token_urlsafe(24)
        self.tickets = tickets or TicketSettings()
        ui = ui or ui_files()
        self.assets = StaticAssets(ui.joinpath("static"))
        self._index = ui.joinpath("index.html")

    def index_html(self) -> bytes:
        return self._index.read_bytes().decode("utf-8").replace(self.TOKEN_PLACEHOLDER, self.token).encode()

    def overview(self) -> dict:
        return {"root": str(self.workspace.root), "home": str(Path.home()), "depth": self.workspace.depth,
                "repos": list(self.workspace.discover()), "openers": self.openers.public(),
                "commands": self.operations.commands.public(),
                "tickets": self.tickets.public()}

    def status(self, name: str) -> dict:
        return self._status(self.workspace.resolve(name))

    def fingerprints(self) -> dict:
        return {"repos": {name: repo.fingerprint() for name, repo in self.workspace.discover().items()}}

    @staticmethod
    def _status(repo: Repository) -> dict:
        """Taken before the status, so a change made while git runs shows up again at the next poll."""
        fingerprint = repo.fingerprint()
        return {**repo.status().to_dict(), "fingerprint": fingerprint}

    def branches(self, name: str) -> dict:
        return self.workspace.resolve(name).branches()

    def prunable(self, name: str) -> dict:
        return self.workspace.resolve(name).prunable_branches()

    def explore(self, name: str) -> Explorer:
        return Explorer(self.workspace.resolve(name))

    def run_op(self, body: dict) -> dict:
        action = self.operations.lookup(body.get("op"))
        repo = self.workspace.resolve(body.get("repo", ""))
        result = action(repo, body)
        return {**result.to_dict(), "status": self._status(repo)}

    def change_root(self, body: dict) -> dict:
        return self.workspace.change_root(body.get("path", ""), body.get("depth"))


Route = Callable[[], dict]


class RequestHandler(BaseHTTPRequestHandler):
    """Bound to an App by make_server(). Every /api call needs the token and a local Host header."""

    server_version = f"RepoCommandCenter/{__version__}"
    app: App

    def log_message(self, *_args):
        pass

    def do_GET(self):
        if not self._host_allowed():
            return self._send_json(403, {"error": "forbidden host"})
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            return self._send(200, self.app.index_html(), HTML_TYPE)
        asset = self.app.assets.find(url.path)
        if asset:
            return self._send(200, *asset)
        self._handle_api(url.path, self._get_routes(parse_qs(url.query)))

    def do_POST(self):
        routes = {
            "/api/op": lambda: self.app.run_op(self._read_json()),
            "/api/root": lambda: self.app.change_root(self._read_json()),
        }
        self._handle_api(urlparse(self.path).path, routes)

    def _get_routes(self, query: dict) -> Dict[str, Route]:
        def arg(key: str, default: str = "") -> str:
            return (query.get(key) or [default])[0]

        repo = arg("repo")
        explore = self.app.explore
        return {
            "/api/repos": self.app.overview,
            "/api/status": lambda: self.app.status(repo),
            "/api/fingerprints": self.app.fingerprints,
            "/api/branches": lambda: self.app.branches(repo),
            "/api/prunable": lambda: self.app.prunable(repo),
            "/api/log": lambda: explore(repo).log(arg("range", "head"), arg("q"), arg("skip", "0"), arg("limit") or None,
                                                arg("author"), arg("between")),
            "/api/digest": lambda: explore(repo).digest(arg("since")),
            "/api/authors": lambda: explore(repo).authors(arg("range", "head")),
            "/api/commit": lambda: explore(repo).commit(arg("rev")),
            "/api/changes": lambda: explore(repo).changes(),
            "/api/diff": lambda: explore(repo).diff(arg("path"), arg("staged") == "1"),
            "/api/file": lambda: explore(repo).file(arg("path"), arg("rev")),
            "/api/stashes": lambda: explore(repo).stashes(),
            "/api/stash": lambda: explore(repo).stash(arg("index")),
            "/api/tags": lambda: explore(repo).tags(),
        }

    def _handle_api(self, path: str, routes: Dict[str, Route]):
        if not self._authorized():
            return self._send_json(401, {"error": "unauthorized"})
        route = routes.get(path)
        if route is None:
            return self._send_json(404, {"error": "not found"})
        self._send_json(*self.invoke(route))

    @staticmethod
    def invoke(route: Route) -> Tuple[int, dict]:
        try:
            return 200, route()
        except LookupError as e:
            return 404, {"error": str(e)}
        except ValueError as e:
            return 400, {"error": str(e)}
        except Exception as e:  # surfaced in the UI's activity log rather than lost
            return 500, {"error": f"{type(e).__name__}: {e}"}

    def _host_allowed(self) -> bool:  # blocks DNS-rebinding attacks
        return (self.headers.get("Host") or "").split(":")[0] in LOCAL_HOSTS

    def _authorized(self) -> bool:
        token = self.headers.get("X-RCC-Token", "")
        return self._host_allowed() and secrets.compare_digest(token, self.app.token)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def _send_json(self, code: int, payload: dict):
        self._send(code, json.dumps(payload).encode(), JSON_TYPE)

    def _send(self, code: int, data: bytes, content_type: str):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)


def make_server(app: App, port: int, attempts: int = 20, server_cls=ThreadingHTTPServer):
    """Bind to the first free port from `port` upwards. Returns (server, actual_port)."""
    handler = type("BoundRequestHandler", (RequestHandler,), {"app": app})
    for candidate in range(port, port + attempts):
        try:
            server = server_cls(("127.0.0.1", candidate), handler)
        except OSError:
            continue
        return server, server.server_address[1]
    raise NoFreePortError(f"no free port in {port}-{port + attempts - 1}")

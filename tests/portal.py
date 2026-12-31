"""A fake MensaMax portal. All data is made up."""

import asyncio
import re
import socket
import ssl
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web
from aiohttp.abc import AbstractResolver, ResolveResult
from aiohttp.test_utils import TestServer

HOST = "portal.example.com"
PROJECT = "project-secret"
FACILITY = "facility-secret"
USERNAME = "username-secret"
PASSWORD = "password-secret"
LOGIN_PATH = "/graphql/auth/login"
BALANCER_COOKIE = "balancer=server/1=="
PORTAL_MESSAGE = "message-from-the-portal"

type Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class FakePortal:
    """Portal with one account, reachable over HTTPS."""

    def __init__(self) -> None:
        """Initialize the portal with a working login and an empty plan."""
        self.person_id: Any = 4711
        self.plan: Any = []
        self.overview: dict[int, Any] = {}  # by calendar week
        self.balancer = False
        self.token_prefix = "token-secret"
        self.login_handler: Handler = self._login
        self.query_handler: Handler = self._query
        self.login_requests: list[Any] = []
        self.query_requests: list[Any] = []
        self.query_cookies: list[dict[str, str]] = []
        self.other_paths: list[str] = []
        self.valid_tokens: set[str] = set()

        app = web.Application()
        app.router.add_post(LOGIN_PATH, self._handle_login)
        app.router.add_post("/graphql/", self._handle_query)
        app.router.add_route("*", "/{path:.*}", self._handle_other)
        self.server = TestServer(app, scheme="https")

    @property
    def last_token(self) -> str:
        """Return the token of the last login."""
        return f"{self.token_prefix}-{len(self.login_requests)}"

    def expire_session(self) -> None:
        """Forget all sessions."""
        self.valid_tokens.clear()

    async def _handle_login(self, request: web.Request) -> web.StreamResponse:
        self.login_requests.append(await request.json())
        # A real load balancer compares the value as it is, without unquoting.
        cookies = request.headers.get("Cookie", "").split("; ")
        if self.balancer and BALANCER_COOKIE not in cookies:
            headers = {"Location": LOGIN_PATH, "Set-Cookie": BALANCER_COOKIE}
            return web.Response(status=307, headers=headers)
        return await self.login_handler(request)

    async def _handle_query(self, request: web.Request) -> web.StreamResponse:
        self.query_requests.append(await request.json())
        self.query_cookies.append(dict(request.cookies))
        return await self.query_handler(request)

    async def _handle_other(self, request: web.Request) -> web.StreamResponse:
        self.other_paths.append(request.path)
        return web.json_response({"status": 0, "text": "wrong-place"})

    async def _login(self, request: web.Request) -> web.StreamResponse:
        expected = {
            "projekt": PROJECT,
            "einrichtung": FACILITY,
            "benutzername": USERNAME,
            "passwort": PASSWORD,
        }
        if self.login_requests[-1] != expected:
            return web.json_response({"status": 3, "text": PORTAL_MESSAGE})
        # Give parallel logins a chance to overlap.
        await asyncio.sleep(0)
        self.valid_tokens.add(self.last_token)
        response = web.json_response({"status": 0, "text": self.last_token})
        # Like many servers, keep the cookie of the browser if there is one.
        if "session" not in request.cookies:
            response.set_cookie("session", self.last_token)
        return response

    async def _query(self, request: web.Request) -> web.StreamResponse:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        # Token and cookie must come from the same login.
        if token not in self.valid_tokens or request.cookies.get("session") != token:
            return web.Response(status=401, text=PORTAL_MESSAGE)
        selection = _parse_selection(self.query_requests[-1]["query"])
        data = {
            "meineDaten": {"personId": self.person_id},
            "meinSpeiseplan": self.plan,
            "bestelluebersicht": self.overview.get(
                (self.query_requests[-1]["variables"] or {}).get("kw", 0), []
            ),
        }
        return web.json_response({"data": _select(data, selection)})


class PortalResolver(AbstractResolver):
    """Send connections for any host to the fake portal."""

    def __init__(self, port: int) -> None:
        """Initialize the resolver."""
        self._port = port

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        """Return the address of the fake portal."""
        return [
            ResolveResult(
                hostname=host,
                host="127.0.0.1",
                port=self._port,
                family=socket.AF_INET,
                proto=0,
                flags=socket.AI_NUMERICHOST,
            )
        ]

    async def close(self) -> None:
        """Do nothing, there is nothing to release."""


type Selection = dict[str, Selection]


def _parse_selection(query: str) -> Selection:
    """Return the requested fields of a query as nested dictionaries."""
    root: Selection = {}
    stack = [root]
    field = ""
    # Arguments are not needed.
    for part in re.findall(r"\w+|[{}]", re.sub(r"\(.*?\)", "", query)):
        if part == "{":
            stack.append(stack[-1][field] if field else root)
        elif part == "}":
            stack.pop()
        elif part != "query" and len(stack) > 1:
            field = part
            stack[-1][field] = {}
    return root


def _select(value: Any, selection: Selection) -> Any:
    """Return only the requested fields, as a GraphQL server does."""
    if isinstance(value, dict):
        return {
            key: _select(item, selection[key])
            for key, item in value.items()
            if key in selection
        }
    if isinstance(value, list):
        return [_select(item, selection) for item in value]
    return value


def respond(
    body: Any = None, *, status: int = 200, text: str | None = None, **headers: str
) -> Handler:
    """Return a handler that always gives the same answer."""

    async def handler(request: web.Request) -> web.StreamResponse:
        if text is not None:
            return web.Response(
                status=status, text=text, content_type="text/html", headers=headers
            )
        return web.json_response(body, status=status, headers=headers)

    return handler


def menu(  # noqa: PLR0913
    dish: str | None = "Nudeln",
    *,
    name: str = "Menü 1",
    ordered: int | None = None,
    issued: int = 0,
    visible: bool = True,
    position: int = 1,
) -> dict[str, Any]:
    """Return a menu as the portal sends it."""
    return {
        "id": position,
        "reihenfolge": position,
        "meinSpeiseplanShow": visible,
        "menuegruppe": {"bezeichnung": name},
        "hauptspeisen": [{"bezeichnung": dish}],
        "meineBestellung": None
        if ordered is None
        else {"anzahl": ordered, "anzahlAusgegeben": issued},
    }


def entry(datum: Any, *menus: Any) -> dict[str, Any]:
    """Return a day as the portal sends it."""
    return {"datum": datum, "menues": list(menus)}


def server_context(certificate: Any) -> ssl.SSLContext:
    """Return the TLS settings of the fake portal."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    certificate.configure_cert(context)
    return context

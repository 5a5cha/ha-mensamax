"""Test the portal client."""

import asyncio
import logging
import traceback
from datetime import date
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web

from custom_components.mensamax_plan import api
from custom_components.mensamax_plan.api import (
    DayPlan,
    DayStatus,
    MensaMaxAuthError,
    MensaMaxClient,
    MensaMaxConnectionError,
    MensaMaxError,
    MensaMaxResponseError,
    OrderedMeal,
)
from custom_components.mensamax_plan.const import DOMAIN

from .conftest import SessionFactory
from .portal import (
    FACILITY,
    HOST,
    LOGIN_PATH,
    PASSWORD,
    PORTAL_MESSAGE,
    PROJECT,
    USERNAME,
    FakePortal,
    Handler,
    PortalResolver,
    entry,
    menu,
    respond,
)

MONDAY = date(2026, 3, 2)
TUESDAY = date(2026, 3, 3)
FRIDAY = date(2026, 3, 6)
MONDAY_TEXT = "2026-03-02T00:00:00+01:00"
TUESDAY_TEXT = "2026-03-03T00:00:00+01:00"

SECRETS = (
    PROJECT,
    FACILITY,
    USERNAME,
    PASSWORD,
    PORTAL_MESSAGE,
    "token-secret",
)


async def _wait_forever(request: web.Request) -> web.StreamResponse:
    await asyncio.sleep(3600)
    raise AssertionError("The client did not give up")


async def _drop_connection(request: web.Request) -> web.StreamResponse:
    assert request.transport is not None
    request.transport.close()
    return web.Response()


async def _break_protocol(request: web.Request) -> web.StreamResponse:
    assert request.transport is not None
    request.transport.write(f"{PORTAL_MESSAGE}\r\n\r\n".encode())
    request.transport.close()
    return web.Response()


async def _damage_content(request: web.Request) -> web.StreamResponse:
    return web.Response(body=b"not gzip", headers={"Content-Encoding": "gzip"})


def _graphql_error(code: Any = None, **data: Any) -> dict[str, Any]:
    error: dict[str, Any] = {"message": PORTAL_MESSAGE}
    if code is not None:
        error["extensions"] = {"code": code}
    return {"errors": [error], "data": data or None}


# Host


@pytest.mark.parametrize(
    "host",
    [
        "",
        "portal",
        "https://portal.example.com",
        "portal.example.com/path",
        "portal.example.com:8443",
        "user:password-secret@portal.example.com",
        "portal.example.com?x=1",
        "portal.example.com#x",
        "portal.example.com\n",
        " portal.example.com",
        "portal..example.com",
        "-portal.example.com",
        "portal.example.com.",
        "127.0.0.1",
        "[::1]",
        "pörtal.example.com",
        "a." * 126 + "example",
    ],
)
async def test_invalid_host(create_session: SessionFactory, host: str) -> None:
    """Test that only plain hostnames are accepted."""
    with pytest.raises(ValueError, match="plain hostname") as error:
        MensaMaxClient(create_session(), host, PROJECT, FACILITY, USERNAME, PASSWORD)
    assert PASSWORD not in str(error.value)


async def test_untrusted_certificate(portal: FakePortal) -> None:
    """Test that nothing is sent to a server with an untrusted certificate."""
    assert portal.server.port is not None
    connector = aiohttp.TCPConnector(resolver=PortalResolver(portal.server.port))
    async with aiohttp.ClientSession(connector=connector) as session:
        client = MensaMaxClient(session, HOST, PROJECT, FACILITY, USERNAME, PASSWORD)
        with pytest.raises(MensaMaxConnectionError, match="Certificate"):
            await client.async_login()
    assert portal.login_requests == []


# Login


async def test_login(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test that the client logs in once, when it needs to."""
    assert portal.login_requests == []

    assert await client.async_get_person_id() == "4711"
    await client.async_get_plan(MONDAY, FRIDAY)

    assert portal.login_requests == [
        {
            "projekt": PROJECT,
            "einrichtung": FACILITY,
            "benutzername": USERNAME,
            "passwort": PASSWORD,
        }
    ]
    assert portal.query_cookies[-1] == {"session": portal.last_token}


async def test_explicit_login(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test that an explicit login always asks the portal."""
    await client.async_login()
    await client.async_login()
    assert len(portal.login_requests) == 2

    await client.async_get_person_id()
    assert len(portal.login_requests) == 2


async def test_parallel_queries_share_login(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test that parallel queries log in once, also after the session expired."""
    await asyncio.gather(*(client.async_get_person_id() for _ in range(3)))
    assert len(portal.login_requests) == 1

    portal.expire_session()
    await asyncio.gather(*(client.async_get_person_id() for _ in range(3)))
    assert len(portal.login_requests) == 2


@pytest.mark.parametrize("status", [200, 400, 401, 403])
async def test_login_rejected(
    client: MensaMaxClient, portal: FakePortal, status: int
) -> None:
    """Test that rejected credentials are tried only once."""
    portal.login_handler = respond({"status": 3, "text": PORTAL_MESSAGE}, status=status)
    with pytest.raises(MensaMaxAuthError):
        await client.async_login()
    with pytest.raises(MensaMaxAuthError):
        await client.async_get_person_id()
    assert len(portal.login_requests) == 1
    assert portal.query_requests == []


@pytest.mark.parametrize(
    "handler",
    [
        respond(text="<html>Wartung</html>"),
        respond(text=""),
        respond(text="[" * 200_000),
        respond(text='{"status": 0, "text":'),
        respond([]),
        respond(None),
        respond({}),
        respond({"status": 3}),
        respond({"text": PORTAL_MESSAGE}),
        respond({"status": None, "text": PORTAL_MESSAGE}),
        respond({"status": True, "text": PORTAL_MESSAGE}),
        respond({"status": "3", "text": PORTAL_MESSAGE}),
        respond({"status": 0, "text": ""}),
        respond({"status": 0, "text": None}),
        respond({"status": 0, "text": "token-secret\r\nX-Header: 1"}),
        respond({"status": 0, "text": "token-secret"}, status=401),
        # The standard error format of ASP.NET has a status, too.
        respond({"title": "Not Found", "status": 404}, status=404),
        respond({"title": "Bad Request", "status": 400}, status=400),
        respond({"status": 3, "text": PORTAL_MESSAGE}, status=404),
        respond({"status": 3, "text": PORTAL_MESSAGE}, status=429),
        respond({"status": 3, "text": PORTAL_MESSAGE}, status=500),
        respond({"status": 3, "text": PORTAL_MESSAGE}, status=503),
        respond(text="<html>Fehler</html>", status=500),
        _break_protocol,
    ],
)
async def test_login_unusable_answer(
    client: MensaMaxClient, portal: FakePortal, handler: Handler
) -> None:
    """Test that an unclear answer does not count as a rejection."""
    working_handler = portal.login_handler
    portal.login_handler = handler
    with pytest.raises(MensaMaxResponseError):
        await client.async_login()

    portal.login_handler = working_handler
    assert await client.async_get_person_id() == "4711"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("target", ["/other", f"https://other.{HOST}/other"])
async def test_login_redirect(
    client: MensaMaxClient, portal: FakePortal, status: int, target: str
) -> None:
    """Test that credentials do not follow a redirect."""
    portal.login_handler = respond(
        {"status": 0, "text": "token-secret"}, status=status, Location=target
    )
    with pytest.raises(MensaMaxResponseError):
        await client.async_login()
    assert portal.other_paths == []


async def test_login_assigned_to_server(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test a load balancer that sets a cookie and wants the login again."""
    portal.balancer = True
    assert await client.async_get_person_id() == "4711"
    assert len(portal.login_requests) == 2
    assert portal.login_requests[0] == portal.login_requests[1]

    # A later login starts without cookies, so it is assigned again.
    portal.expire_session()
    assert await client.async_get_person_id() == "4711"
    assert len(portal.login_requests) == 4


@pytest.mark.parametrize(
    ("status", "location", "cookie", "attempts"),
    [
        (307, LOGIN_PATH, "balancer=1", 2),
        (308, f"https://{HOST}{LOGIN_PATH}", "balancer=1", 2),
        (307, f"https://{HOST}:443{LOGIN_PATH}", "balancer=1", 2),
        (307, LOGIN_PATH, "", 1),
        (302, LOGIN_PATH, "balancer=1", 1),
        (307, "", "balancer=1", 1),
        (307, LOGIN_PATH, "balancer=1; Path=/other", 1),
        (307, "/other", "balancer=1", 1),
        (307, f"{LOGIN_PATH}?again=1", "balancer=1", 1),
        (307, f"http://{HOST}{LOGIN_PATH}", "balancer=1", 1),
        (307, f"https://{HOST}:8443{LOGIN_PATH}", "balancer=1", 1),
        (307, f"https://other.{HOST}{LOGIN_PATH}", "balancer=1", 1),
        (307, "https://[broken", "balancer=1", 1),
    ],
)
async def test_login_redirect_loop(  # noqa: PLR0913, PLR0917
    client: MensaMaxClient,
    portal: FakePortal,
    status: int,
    location: str,
    cookie: str,
    attempts: int,
) -> None:
    """Test that the login is sent twice at most, and only to its own address."""
    headers = {"Location": location} | ({"Set-Cookie": cookie} if cookie else {})
    portal.login_handler = respond(text="", status=status, **headers)
    with pytest.raises(MensaMaxResponseError):
        await client.async_login()
    assert len(portal.login_requests) == attempts
    assert portal.other_paths == []


async def test_login_rejected_after_assignment(
    create_session: SessionFactory, portal: FakePortal
) -> None:
    """Test that a wrong password is sent to the responsible server only once."""
    portal.balancer = True
    client = MensaMaxClient(
        create_session(), HOST, PROJECT, FACILITY, USERNAME, "wrong"
    )
    for _ in range(2):
        with pytest.raises(MensaMaxAuthError):
            await client.async_login()
    assert len(portal.login_requests) == 2


async def test_connection_errors(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test a slow and an unreachable portal, and the recovery."""
    working_handler = portal.login_handler
    portal.login_handler = _wait_forever
    with (
        patch.object(api, "_TIMEOUT", aiohttp.ClientTimeout(total=0.1)),
        pytest.raises(MensaMaxConnectionError, match="in time"),
    ):
        await client.async_login()

    portal.login_handler = _drop_connection
    with pytest.raises(MensaMaxConnectionError):
        await client.async_login()

    portal.login_handler = working_handler
    assert await client.async_get_person_id() == "4711"


# Session


@pytest.mark.parametrize(
    "rejection",
    [
        respond(status=401),
        respond(status=403),
        respond(text="", status=302, Location="/Login.aspx?ReturnUrl=%2fgraphql"),
        respond(text="", status=302, Location="Login.aspx"),
        respond(_graphql_error("AUTH_NOT_AUTHENTICATED")),
        respond(_graphql_error("unauthenticated"), status=500),
        respond(_graphql_error(), status=500),
    ],
)
async def test_session_rejected(
    client: MensaMaxClient, portal: FakePortal, rejection: Handler
) -> None:
    """Test exactly one new login, and an error if that does not help."""
    working_handler = portal.query_handler
    await client.async_login()

    async def reject_once(request: web.Request) -> web.StreamResponse:
        portal.query_handler = working_handler
        return await rejection(request)

    portal.query_handler = reject_once
    assert await client.async_get_person_id() == "4711"
    assert len(portal.login_requests) == 2
    assert len(portal.query_requests) == 2

    portal.query_handler = rejection
    with pytest.raises(MensaMaxResponseError):
        await client.async_get_person_id()
    assert len(portal.login_requests) == 3
    assert len(portal.query_requests) == 4


async def test_new_session_rejected(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test that a rejected new session does not cause a second login."""
    portal.query_handler = respond(status=401)
    with pytest.raises(MensaMaxResponseError):
        await client.async_get_person_id()
    assert len(portal.login_requests) == 1
    assert len(portal.query_requests) == 1


async def test_one_request_at_a_time(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test that a late answer cannot replace the cookies of a new session."""
    await client.async_login()
    portal.expire_session()
    working_handler = portal.query_handler
    running = 0

    async def answer(request: web.Request) -> web.StreamResponse:
        nonlocal running
        running += 1
        assert running == 1
        await asyncio.sleep(0.01)
        response = await working_handler(request)
        if response.status == HTTPStatus.UNAUTHORIZED:
            response.set_cookie("session", "old")
        running -= 1
        return response

    portal.query_handler = answer
    await asyncio.gather(*(client.async_get_person_id() for _ in range(3)))
    assert len(portal.login_requests) == 2


async def test_parallel_rejections(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test that waiting queries do not cause needless logins."""
    await client.async_login()
    portal.query_handler = respond(status=401)
    results = await asyncio.gather(
        *(client.async_get_person_id() for _ in range(2)), return_exceptions=True
    )
    assert all(isinstance(result, MensaMaxResponseError) for result in results)
    # One for the old session of the first query, one for the second query.
    assert len(portal.login_requests) == 3


@pytest.mark.parametrize("compressed", [True, False])
async def test_huge_answer(
    client: MensaMaxClient, portal: FakePortal, compressed: bool
) -> None:
    """Test that the portal cannot fill the memory."""

    async def answer(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse()
        if compressed:
            response.enable_compression()
        await response.prepare(request)
        for _ in range(6):
            await response.write(b" " * 1024 * 1024)
        await response.write(b'{"data": {"meineDaten": {"personId": 1}}}')
        return response

    portal.query_handler = answer
    with pytest.raises(MensaMaxResponseError, match="too long"):
        await client.async_get_person_id()


async def test_invalid_unicode(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test that nothing is used that Home Assistant could not store."""
    portal.plan = [entry(f"{MONDAY}T00:00:00+01:00", menu("\ud800", ordered=1))]
    plan = await client.async_get_plan(MONDAY, FRIDAY)
    assert plan[MONDAY].meals[0].dish is None
    portal.person_id = "\ud800"
    with pytest.raises(MensaMaxResponseError):
        await client.async_get_person_id()


async def test_session_that_raises_for_status(
    portal: FakePortal, create_session: SessionFactory
) -> None:
    """Test that the settings of the session do not hide a rejection."""
    session = create_session()
    portal.login_handler = respond({"status": 3, "text": PORTAL_MESSAGE}, status=401)
    client = MensaMaxClient(session, HOST, PROJECT, FACILITY, USERNAME, PASSWORD)
    with (
        patch.object(session, "_raise_for_status", True),
        pytest.raises(MensaMaxAuthError),
    ):
        await client.async_login()


async def test_expired_cookie_is_dropped(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test that the cookie of an expired session is not used again."""
    await client.async_login()
    portal.expire_session()
    assert await client.async_get_person_id() == "4711"
    assert portal.query_cookies == [
        {"session": "token-secret-1"},
        {"session": "token-secret-2"},
    ]


async def test_session_expired_and_password_changed(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test that a rejection of the new login is an authentication error."""
    await client.async_login()
    portal.expire_session()
    portal.login_handler = respond({"status": 3, "text": PORTAL_MESSAGE})
    with pytest.raises(MensaMaxAuthError):
        await client.async_get_person_id()
    assert len(portal.login_requests) == 2


@pytest.mark.parametrize(
    "handler",
    [
        respond(text="<html>Wartung</html>"),
        respond(text="<html>Fehler</html>", status=500),
        respond({"data": {"meinSpeiseplan": []}}, status=500),
        respond({"errors": []}, status=500),
        respond({"errors": [None]}, status=500),
        respond(text="", status=302, Location="/wartung.html"),
        respond([]),
        respond({}),
        respond({"data": None}),
        respond({"data": []}),
        respond({"data": {}}),
        respond({"data": {"meinSpeiseplan": None}}),
        respond({"data": {"meinSpeiseplan": {}}}),
        respond(_graphql_error()),
        respond(_graphql_error("OTHER")),
        respond(_graphql_error(7)),
        respond({"errors": PORTAL_MESSAGE, "data": {"meinSpeiseplan": []}}),
        # Partial data must not be used.
        respond(_graphql_error(meinSpeiseplan=[entry(MONDAY_TEXT, menu())])),
        _break_protocol,
        _damage_content,
    ],
)
async def test_plan_unusable_answer(
    client: MensaMaxClient, portal: FakePortal, handler: Handler
) -> None:
    """Test that the query is not repeated and the next one logs in again."""
    working_handler = portal.query_handler
    portal.query_handler = handler
    with pytest.raises(MensaMaxResponseError):
        await client.async_get_plan(MONDAY, FRIDAY)
    assert len(portal.login_requests) == 1
    assert len(portal.query_requests) == 1

    portal.query_handler = working_handler
    assert await client.async_get_plan(MONDAY, FRIDAY) == {}
    assert len(portal.login_requests) == 2


async def test_session_kept_after_connection_error(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test that a lost connection does not cause a new login."""
    working_handler = portal.query_handler
    portal.query_handler = _drop_connection
    with pytest.raises(MensaMaxConnectionError):
        await client.async_get_person_id()

    portal.query_handler = working_handler
    assert await client.async_get_person_id() == "4711"
    assert len(portal.login_requests) == 1


async def test_clients_are_independent(
    portal: FakePortal, create_session: SessionFactory
) -> None:
    """Test that every client uses its own token and cookie."""
    clients = [
        MensaMaxClient(create_session(), HOST, PROJECT, FACILITY, USERNAME, PASSWORD)
        for _ in range(2)
    ]
    for client in clients:
        await client.async_login()
    for client in clients:
        await client.async_get_person_id()

    assert portal.query_cookies == [
        {"session": "token-secret-1"},
        {"session": "token-secret-2"},
    ]

    rejected = MensaMaxClient(
        create_session(), HOST, PROJECT, FACILITY, USERNAME, "wrong"
    )
    with pytest.raises(MensaMaxAuthError):
        await rejected.async_login()
    assert await clients[0].async_get_person_id() == "4711"


# Person


@pytest.mark.parametrize(("value", "expected"), [(4711, "4711"), ("abc-1", "abc-1")])
async def test_person_id(
    client: MensaMaxClient, portal: FakePortal, value: Any, expected: str
) -> None:
    """Test the identifier of the account."""
    portal.person_id = value
    assert await client.async_get_person_id() == expected


@pytest.mark.parametrize("value", [None, "", " ", "0", 0, True, 1.5, {}, []])
async def test_person_id_unusable(
    client: MensaMaxClient, portal: FakePortal, value: Any
) -> None:
    """Test that an unusable identifier is an error."""
    portal.person_id = value
    with pytest.raises(MensaMaxResponseError):
        await client.async_get_person_id()


async def test_person_missing(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test an answer without personal data."""
    portal.query_handler = respond({"data": {"meineDaten": None}})
    with pytest.raises(MensaMaxResponseError):
        await client.async_get_person_id()


# Plan


@pytest.mark.parametrize(
    ("menus", "expected"),
    [
        pytest.param([], DayPlan(MONDAY, DayStatus.NO_OFFER), id="no menus"),
        pytest.param(
            [menu(visible=False), menu(visible=False)],
            DayPlan(MONDAY, DayStatus.NO_OFFER),
            id="only hidden menus",
        ),
        pytest.param(
            [menu(visible=False), menu()],
            DayPlan(MONDAY, DayStatus.NOT_ORDERED),
            id="not ordered",
        ),
        pytest.param(
            [menu(ordered=0)],
            DayPlan(MONDAY, DayStatus.NOT_ORDERED),
            id="ordered zero times",
        ),
        pytest.param(
            [menu("Suppe"), menu(ordered=1, position=2, name="Menü 2")],
            DayPlan(
                MONDAY,
                DayStatus.ORDERED,
                (OrderedMeal("Nudeln", "Menü 2", picked_up=False),),
            ),
            id="ordered",
        ),
        pytest.param(
            [menu(ordered=1, visible=False), menu("Suppe")],
            DayPlan(
                MONDAY,
                DayStatus.ORDERED,
                (OrderedMeal("Nudeln", "Menü 1", picked_up=False),),
            ),
            id="ordered and hidden",
        ),
        pytest.param(
            [
                {**menu("Obst", ordered=1, name="Extra"), "reihenfolge": False},
                menu("Salat", ordered=1, position=2, name="Menü 2"),
                menu(ordered=2, position=1),
            ],
            DayPlan(
                MONDAY,
                DayStatus.ORDERED,
                (
                    OrderedMeal("Nudeln", "Menü 1", picked_up=False),
                    OrderedMeal("Salat", "Menü 2", picked_up=False),
                    OrderedMeal("Obst", "Extra", picked_up=False),
                ),
            ),
            id="several orders",
        ),
        pytest.param(
            [
                {
                    **menu(ordered=1),
                    "hauptspeisen": [
                        {"bezeichnung": " Nudeln\n mit  Soße "},
                        {"bezeichnung": "Salat"},
                    ],
                }
            ],
            DayPlan(
                MONDAY,
                DayStatus.ORDERED,
                (OrderedMeal("Nudeln mit Soße, Salat", "Menü 1", picked_up=False),),
            ),
            id="several dishes",
        ),
    ],
)
async def test_day_status(
    client: MensaMaxClient,
    portal: FakePortal,
    menus: list[Any],
    expected: DayPlan,
) -> None:
    """Test the status and the meals of a day."""
    portal.plan = [entry(MONDAY_TEXT, *menus)]
    assert await client.async_get_plan(MONDAY, FRIDAY) == {MONDAY: expected}


async def test_day_without_menu_list(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test a day without meals, as the portal sends it."""
    portal.plan = [{"datum": MONDAY_TEXT, "menues": None}]
    assert await client.async_get_plan(MONDAY, FRIDAY) == {
        MONDAY: DayPlan(MONDAY, DayStatus.NO_OFFER)
    }


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ({"anzahlAusgegeben": 0}, False),
        ({"anzahlAusgegeben": 1}, True),
        ({"anzahlAusgegeben": None}, None),
        ({"anzahlAusgegeben": True}, None),
        ({"anzahlAusgegeben": -1}, None),
        ({}, None),
    ],
)
async def test_picked_up(
    client: MensaMaxClient,
    portal: FakePortal,
    order: dict[str, Any],
    expected: bool | None,
) -> None:
    """Test that an unclear pickup does not hide the order."""
    portal.plan = [
        entry(MONDAY_TEXT, {**menu(), "meineBestellung": {"anzahl": 1, **order}})
    ]
    plan = await client.async_get_plan(MONDAY, FRIDAY)
    assert plan[MONDAY].status is DayStatus.ORDERED
    assert [meal.picked_up for meal in plan[MONDAY].meals] == [expected]


@pytest.mark.parametrize(
    "dishes", [None, [], [None], [{}], [{"bezeichnung": None}], [{"bezeichnung": " "}]]
)
async def test_order_without_names(
    client: MensaMaxClient, portal: FakePortal, dishes: Any
) -> None:
    """Test that missing names do not hide an order."""
    portal.plan = [
        entry(
            MONDAY_TEXT,
            {**menu(ordered=1), "hauptspeisen": dishes, "menuegruppe": None},
        )
    ]
    assert await client.async_get_plan(MONDAY, FRIDAY) == {
        MONDAY: DayPlan(
            MONDAY, DayStatus.ORDERED, (OrderedMeal(None, None, picked_up=False),)
        )
    }


@pytest.mark.parametrize(
    "unreadable",
    [
        None,
        {},
        entry(None),
        entry("no date"),
        entry("2026-03-02T00:00:00"),
        entry("0001-01-01T00:00:00+14:00"),
        {"datum": MONDAY_TEXT},
        {"datum": MONDAY_TEXT, "menues": {}},
        entry(MONDAY_TEXT, None),
        entry(MONDAY_TEXT, {**menu(), "meinSpeiseplanShow": None}),
        entry(MONDAY_TEXT, {**menu(), "meineBestellung": {}}),
        entry(MONDAY_TEXT, {**menu(), "meineBestellung": []}),
        entry(MONDAY_TEXT, {**menu(), "meineBestellung": {"anzahl": None}}),
        entry(MONDAY_TEXT, {**menu(), "meineBestellung": {"anzahl": -1}}),
        entry(MONDAY_TEXT, {**menu(), "meineBestellung": {"anzahl": True}}),
        entry(
            MONDAY_TEXT,
            {key: value for key, value in menu().items() if key != "meineBestellung"},
        ),
    ],
)
async def test_unreadable_day(
    client: MensaMaxClient, portal: FakePortal, unreadable: Any
) -> None:
    """Test that an unreadable day is missing and the others are kept."""
    portal.plan = [unreadable, entry(TUESDAY_TEXT, menu())]
    assert await client.async_get_plan(MONDAY, FRIDAY) == {
        TUESDAY: DayPlan(TUESDAY, DayStatus.NOT_ORDERED)
    }


async def test_contradicting_days(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test that a day with several entries is missing."""
    portal.plan = [
        entry(MONDAY_TEXT, menu(ordered=1)),
        entry(MONDAY_TEXT, menu()),
        entry(MONDAY_TEXT, menu()),
        entry(TUESDAY_TEXT),
    ]
    assert list(await client.async_get_plan(MONDAY, FRIDAY)) == [TUESDAY]


@pytest.mark.parametrize(
    ("start", "end", "von", "bis", "days"),
    [
        pytest.param(
            date(2026, 3, 27),
            date(2026, 3, 30),
            "2026-03-27T00:00:00+01:00",
            "2026-03-30T23:59:59+02:00",
            {
                "2026-03-27T00:00:00+01:00": date(2026, 3, 27),
                "2026-03-29T22:00:00Z": date(2026, 3, 30),
            },
            id="start of summer time",
        ),
        pytest.param(
            date(2026, 10, 23),
            date(2026, 10, 26),
            "2026-10-23T00:00:00+02:00",
            "2026-10-26T23:59:59+01:00",
            {
                "2026-10-22T22:00:00.0000000Z": date(2026, 10, 23),
                "2026-10-26T00:00:00+01:00": date(2026, 10, 26),
            },
            id="end of summer time",
        ),
        pytest.param(
            date(2026, 12, 31),
            date(2027, 1, 1),
            "2026-12-31T00:00:00+01:00",
            "2027-01-01T23:59:59+01:00",
            {
                "2026-12-31T00:00:00+01:00": date(2026, 12, 31),
                "2026-12-31T23:00:00Z": date(2027, 1, 1),
            },
            id="new year",
        ),
    ],
)
async def test_dates(  # noqa: PLR0913, PLR0917
    client: MensaMaxClient,
    portal: FakePortal,
    start: date,
    end: date,
    von: str,
    bis: str,
    days: dict[str, date],
) -> None:
    """Test the requested range and the calendar days of the answer."""
    portal.plan = [entry(text) for text in days]
    plan = await client.async_get_plan(start, end)
    assert list(plan) == list(days.values())
    assert portal.query_requests[-1]["variables"] == {"von": von, "bis": bis}


async def test_range(client: MensaMaxClient, portal: FakePortal) -> None:
    """Test that days outside the range are left out."""
    portal.plan = [entry(MONDAY_TEXT), entry(TUESDAY_TEXT)]
    assert list(await client.async_get_plan(MONDAY, MONDAY)) == [MONDAY]
    with pytest.raises(ValueError, match="start"):
        await client.async_get_plan(TUESDAY, MONDAY)


# Secrets


@pytest.mark.parametrize("target", ["login_handler", "query_handler"])
@pytest.mark.parametrize(
    "handler",
    [
        respond({"status": 3, "text": PORTAL_MESSAGE}),
        respond(text=PORTAL_MESSAGE),
        respond(text=PORTAL_MESSAGE, status=401),
        respond(text=PORTAL_MESSAGE, status=500),
        respond(text="", status=302, Location=f"/{PORTAL_MESSAGE}"),
        respond(_graphql_error()),
        respond({"data": {"meinSpeiseplan": [{"datum": PORTAL_MESSAGE}]}}),
        _break_protocol,
        _drop_connection,
    ],
)
async def test_no_secrets_exposed(
    client: MensaMaxClient,
    portal: FakePortal,
    caplog: pytest.LogCaptureFixture,
    target: str,
    handler: Handler,
) -> None:
    """Test that errors, logs and the representation contain no secrets."""
    # The server runs in the same process, only the client matters here.
    caplog.set_level(logging.DEBUG)
    setattr(portal, target, handler)
    error: MensaMaxError | None = None
    try:
        await client.async_get_plan(MONDAY, FRIDAY)
    except MensaMaxError as err:
        error = err
    exposed = [repr(client), str(client)]
    if error is not None:
        # Nothing chained: the original exceptions hold headers and content.
        assert error.__cause__ is None
        assert error.__context__ is None
        exposed += [repr(error), "".join(traceback.format_exception(error))]
    exposed += [
        record.getMessage()
        for record in caplog.records
        if not record.name.startswith("aiohttp.")
        or record.name in ("aiohttp.client", "aiohttp.internal")
    ]
    for text in exposed:
        for secret in SECRETS:
            assert secret not in text


# Repository rules


def test_read_only() -> None:
    """Test that the integration contains no GraphQL operation that writes."""
    root = Path(__file__).parent.parent / "custom_components" / DOMAIN
    files = [path for path in root.rglob("*") if path.suffix in (".py", ".json")]
    assert files
    for path in files:
        assert "mutation" not in path.read_text(encoding="utf-8").lower()


def test_client_without_home_assistant() -> None:
    """Test that the client does not import Home Assistant."""
    assert api.__file__ is not None
    assert "homeassistant" not in Path(api.__file__).read_text(encoding="utf-8")


# Pickup times


@pytest.mark.parametrize(
    ("time_text", "expected"),
    [
        ("2026-03-02T12:34:00+01:00", "2026-03-02T12:34:00+01:00"),
        ("2026-03-02T11:34:00Z", "2026-03-02T12:34:00+01:00"),
        ("2026-03-02T12:34:00", "2026-03-02T12:34:00+01:00"),
        ("2026-03-02", None),
        ("0001-01-01T00:00:00+14:00", None),
        ("0001-01-01T00:00:00", None),
        ("2026-03-03T12:34:00", None),
        ("Tomorrow", None),
        ("", None),
        (None, None),
        (7, None),
    ],
)
async def test_pickup_times(
    client: MensaMaxClient, portal: FakePortal, time_text: Any, expected: str | None
) -> None:
    """Test the pickup time, with unreadable entries around it."""
    portal.plan = [
        entry(MONDAY_TEXT, menu(ordered=1, issued=1, position=7)),
        entry(TUESDAY_TEXT, menu(ordered=1, position=8), {**menu(), "id": None}),
    ]
    portal.overview = {
        10: [
            None,
            {"bestellungen": None},
            {
                "bestellungen": [
                    None,
                    {"tblMenueId": None, "ausgabedatum": MONDAY_TEXT},
                    {"tblMenueId": 7, "ausgabedatum": time_text},
                    {"tblMenueId": 8, "ausgabedatum": MONDAY_TEXT},
                ]
            },
        ]
    }
    plan = await client.async_get_plan(MONDAY, FRIDAY)
    result = await client.async_add_pickup_times(plan)
    (meal,) = result[MONDAY].meals
    assert (meal.picked_up_at and meal.picked_up_at.isoformat()) == expected
    assert result[TUESDAY] == plan[TUESDAY]
    assert portal.query_requests[-1]["variables"] == {"kw": 10, "year": 2026}
    assert len(portal.query_requests) == 2


async def test_pickup_times_of_equal_menus(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test two days with the same menu ID, and two pickups on one day."""
    portal.plan = [
        entry(day, menu(ordered=2, issued=2)) for day in (MONDAY_TEXT, TUESDAY_TEXT)
    ]
    portal.overview = {
        10: [
            {
                "bestellungen": [
                    {"tblMenueId": 1, "ausgabedatum": f"2026-03-{time}:00+01:00"}
                    for time in ("02T12:15", "02T12:10", "02T12:30", "03T12:35")
                ]
            }
        ]
    }
    plan = await client.async_get_plan(MONDAY, FRIDAY)
    result = await client.async_add_pickup_times(plan)
    times = [meal.picked_up_at for day in result.values() for meal in day.meals]
    assert [f"{time:%d %H:%M}" for time in times if time] == ["02 12:10", "03 12:35"]


async def test_pickup_times_not_needed(
    client: MensaMaxClient, portal: FakePortal
) -> None:
    """Test that nothing is requested without a pickup."""
    portal.plan = [entry(MONDAY_TEXT, menu(ordered=1))]
    plan = await client.async_get_plan(MONDAY, FRIDAY)
    assert await client.async_add_pickup_times(plan) == plan
    assert len(portal.query_requests) == 1

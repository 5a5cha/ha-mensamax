"""Test the script that checks a real portal, against the fake one."""

import logging
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web

from custom_components.mensamax_plan.api import MensaMaxClient
from scripts import check_portal
from scripts.check_portal import Output, Settings, async_check, describe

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
    entry,
    menu,
    respond,
)

MONDAY = date(2026, 3, 2)
PERSON_ID = 471147
OTHER_HOST = "personal-name.example.org"
SETTINGS = Settings(HOST, PROJECT, FACILITY, USERNAME, PASSWORD, MONDAY)
PLAN = [
    entry("2026-03-02T00:00:00+01:00", menu("Geheimgericht", ordered=1, name="Extra")),
    entry("2026-03-03T00:00:00+01:00", menu("Geheimgericht")),
    entry("2026-03-04T00:00:00+01:00"),
    entry("2026-03-05", menu()),
]
PRIVATE = (
    PROJECT,
    FACILITY,
    USERNAME,
    PASSWORD,
    PORTAL_MESSAGE,
    "token-secret",
    "server/1",
    str(PERSON_ID),
    HOST,
    OTHER_HOST,
    "GEHEIM",
    "Geheimgericht",
    "Extra",
    "2026-03",
)


def _output(report: list[str], private: list[str] | None = None) -> Output:
    return Output(report.append, (private if private is not None else []).append)


@pytest.fixture
def lines() -> Iterator[list[str]]:
    """Collect the report and check that it contains no personal data."""
    collected: list[str] = []
    yield collected
    text = "\n".join(collected)
    assert text
    for value in PRIVATE:
        assert value not in text


async def test_report(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test the report of a working portal."""
    portal.plan = PLAN
    portal.person_id = PERSON_ID
    assert await async_check(create_session(), SETTINGS, _output(lines))

    assert len(portal.login_requests) == 1
    assert "  Ergebnis: Client erkennt die fehlende Anmeldung" in lines
    assert "  Aufbau: {status: int, text: str}" in lines
    assert "  Cookies nach der Anmeldung: 1" in lines
    assert "  Einträge vom Portal: 4, davon verwertet: 3" in lines
    assert "  ordered: 1" in lines
    assert "  Format von datum: JJJJ-MM-TT, JJJJ-MM-TTT00:00:00+01:00" in lines
    # The fake portal ignores the range.
    assert "  Gesuchter Tag geliefert: ja" in lines
    assert "  Weitere Tage geliefert: JA" in lines
    assert "  Kennung vorhanden, noch kein Vergleich" in lines
    structure = next(line for line in lines if "meinSpeiseplan:" in line)
    assert "meineBestellung: null | {anzahl: int, anzahlAusgegeben: int}" in structure


async def test_person_comparison(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test that the second run recognizes the account."""
    portal.person_id = PERSON_ID
    private: list[str] = []
    await async_check(create_session(), SETTINGS, _output(lines, private))
    assert len(private) == 1
    value = private[0].rpartition(" ")[2]
    assert value not in "\n".join(lines)

    second = replace(SETTINGS, comparison=value)
    await async_check(create_session(), second, _output(lines, private))
    assert "  Gleich wie beim ersten Start: ja" in lines

    portal.person_id = PERSON_ID + 1
    await async_check(create_session(), second, _output(lines, private))
    assert "  Gleich wie beim ersten Start: NEIN" in lines
    assert len(private) == 1


async def test_redirect_target_is_private(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test that only the user sees where a redirect leads."""
    portal.login_handler = respond(
        text="", status=302, Location=f"https://{OTHER_HOST}/{PORTAL_MESSAGE}"
    )
    private: list[str] = []
    assert not await async_check(create_session(), SETTINGS, _output(lines, private))
    assert "  Weiterleitung: anderer Host" in lines
    assert "  Zielpfad: /<anderer Teil>" in lines
    assert private == [f"Weiterleitung nach: {OTHER_HOST}/{PORTAL_MESSAGE}"]


@pytest.mark.parametrize(
    ("location", "expected", "expected_private"),
    [
        (
            LOGIN_PATH,
            ["  Zielpfad: /graphql/auth/login", "  Ziel mit Parametern: nein"],
            [],
        ),
        (
            f"/Login.aspx?x={PORTAL_MESSAGE}",
            ["  Zielpfad: /Login.aspx", "  Ziel mit Parametern: ja"],
            [],
        ),
        (
            f"/(S({PORTAL_MESSAGE}))/{PROJECT}/login",
            ["  Zielpfad: /<anderer Teil>/<anderer Teil>/login"],
            [f"Weiterleitung nach: {HOST}/(...)/{PROJECT}/login"],
        ),
        (
            f"http://{HOST}/login",
            ["  Ziel: ACHTUNG, anderes Protokoll oder anderer Port"],
            [],
        ),
    ],
)
async def test_redirect_path(  # noqa: PLR0913, PLR0917
    portal: FakePortal,
    create_session: SessionFactory,
    lines: list[str],
    location: str,
    expected: list[str],
    expected_private: list[str],
) -> None:
    """Test that the report shows only known parts of a redirect target."""
    portal.login_handler = respond(
        text="", status=307, Location=location, **{"Set-Cookie": "balancer=1"}
    )
    private: list[str] = []
    assert not await async_check(create_session(), SETTINGS, _output(lines, private))
    assert set(expected) <= set(lines)
    assert "  Cookies nach der Anmeldung: 1" in lines
    assert private == expected_private
    # Only the login address itself gets the login once more.
    repeated = location == LOGIN_PATH
    assert len(portal.login_requests) == (2 if repeated else 1)
    assert not portal.other_paths


@pytest.mark.parametrize(
    ("single", "found"),
    [
        ([entry("2026-03-04T00:00:00+01:00")], "ja"),
        ([{"datum": "2026-03-04T00:00:00+01:00", "menues": None}], "ja"),
        ([entry("2026-03-04")], "NEIN"),
        ([], "NEIN"),
    ],
)
async def test_single_day(
    portal: FakePortal,
    create_session: SessionFactory,
    lines: list[str],
    single: list[Any],
    found: str,
) -> None:
    """Test a portal that respects the range, also with an unreadable day."""
    working_handler = portal.query_handler

    async def answer(request: web.Request) -> web.StreamResponse:
        variables = portal.query_requests[-1]["variables"]
        if variables and variables["von"][:10] == variables["bis"][:10]:
            portal.plan = single
        return await working_handler(request)

    portal.plan = PLAN[:3]
    portal.query_handler = answer
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert f"  Gesuchter Tag geliefert: {found}" in lines
    assert "  Weitere Tage geliefert: nein" in lines


async def test_single_day_fails(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test that a failed query does not count as a missing day."""
    working_handler = portal.query_handler

    async def fail_for_single_day(request: web.Request) -> web.StreamResponse:
        variables = portal.query_requests[-1]["variables"]
        if variables and variables["von"][:10] == variables["bis"][:10]:
            return web.Response(status=503)
        return await working_handler(request)

    portal.plan = PLAN
    portal.query_handler = fail_for_single_day
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert "  Fehler: Unexpected HTTP status 503" in lines
    assert not any("Gesuchter Tag" in line for line in lines)


async def test_person_query_rejected(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test a session that is rejected only for the account."""
    working_handler = portal.query_handler

    async def reject_person(request: web.Request) -> web.StreamResponse:
        if "personId" in portal.query_requests[-1]["query"]:
            return web.Response(status=401)
        return await working_handler(request)

    portal.query_handler = reject_person
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert "  Fehler: Das Portal lehnt Sitzung oder Berechtigung ab" in lines
    assert len(portal.login_requests) == 1


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        (
            respond({"status": 3, "text": PORTAL_MESSAGE}),
            "  Statuswert der Anmeldung: 3",
        ),
        (respond(text=PORTAL_MESSAGE), "  Inhalt: kein JSON oder null"),
        (respond({"status": False, "Geheimgericht": 1}), "  HTTP-Status: 200"),
        (
            respond(text="", status=302, Location=f"https://{HOST}/{PORTAL_MESSAGE}"),
            "  Weiterleitung: derselbe Host",
        ),
        (
            respond(text="", status=302, Location=f"/{PORTAL_MESSAGE}"),
            "  Weiterleitung: derselbe Host",
        ),
        (
            respond(text="", status=302, Location="https://[broken"),
            "  Weiterleitung: unlesbares Ziel",
        ),
        (
            respond(text="", status=302, Location="https://xn--.invalid/login"),
            "  Weiterleitung: unlesbares Ziel",
        ),
    ],
)
async def test_login_fails(
    portal: FakePortal,
    create_session: SessionFactory,
    lines: list[str],
    handler: Handler,
    expected: str,
) -> None:
    """Test that the script stops after a failed login."""
    portal.login_handler = handler
    assert not await async_check(create_session(), SETTINGS, _output(lines))
    assert expected in lines
    assert not any("False" in line for line in lines)
    assert len(portal.login_requests) == 1
    assert len(portal.query_requests) == 1


async def test_login_assigned_to_server(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test the whole check behind a load balancer."""
    portal.balancer = True
    portal.plan = PLAN
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert "  Cookies nach der Anmeldung: 2" in lines
    rest = "mit Sonderzeichen: ja, mit Anführungszeichen: nein"
    first = f"0 Cookies gesendet, danach geändert: ja, {rest}"
    second = f"1 Cookies gesendet, danach geändert: ja, {rest}"
    assert f"  Anfrage 1: {first}" in lines
    assert f"  Anfrage 2: {second}" in lines
    assert len(portal.login_requests) == 2


async def test_overview(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test the comparison of the meal plan with the order overview."""
    portal.plan = [
        entry(
            "2026-03-02T00:00:00+01:00",
            menu(ordered=1, issued=1, position=8001),
            menu(ordered=0, issued=1, position=8002),
            {**menu(), "id": None},
        ),
        entry("2026-03-10T00:00:00+01:00", menu(ordered=1, position=8003)),
        {"datum": "2026-03-11T00:00:00+01:00", "menues": None},
        {"datum": "2026-03-12T00:00:00+01:00", "menues": {}},
        entry(
            "2026-03-13T00:00:00+01:00", {**menu(position=8006)}, menu(position=8007)
        ),
        # Outside of the range.
        entry("2026-03-16T00:00:00+01:00", menu(ordered=1, position=8005)),
    ]
    portal.plan[4]["menues"][0]["meineBestellung"] = []
    portal.plan[4]["menues"][1]["meineBestellung"] = {
        "anzahl": True,
        "anzahlAusgegeben": True,
    }
    issued = {"anzahlAusgegeben": 1, "ausgabedatum": "2026-03-02T12:34:00"}
    open_order = {"anzahlAusgegeben": 0, "ausgabedatum": None}
    portal.overview = {
        10: [
            {
                "date": "2026-03-02T00:00:00",
                "bestellungen": [
                    {"tblMenueId": 8001, **issued},
                    {"tblMenueId": 8001, **issued},
                    None,
                ],
            },
            {"date": "Geheimgericht", "bestellungen": []},
            {"date": None, "bestellungen": None},
            {"date": "2026-03-03T00:00:00", "bestellungen": None},
            {"date": "2026-03-04T00:00:00", "bestellungen": "Geheimgericht"},
            # The same menu on another day is another order.
            {
                "date": "2026-03-05T00:00:00",
                "bestellungen": [
                    {
                        "tblMenueId": 8003,
                        "anzahlAusgegeben": 0,
                        "ausgabedatum": "2026-03-05",
                    }
                ],
            },
        ],
        11: [
            {
                "date": "2026-03-11T00:00:00+01:00",
                "bestellungen": [{"tblMenueId": 8004, **open_order}],
            },
            # Outside of the range, as if the check did not start on a Monday.
            {
                "date": "2026-03-16T00:00:00+01:00",
                "bestellungen": [{"tblMenueId": 8005, **open_order}],
            },
        ],
    }
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert lines[lines.index("6. Vergleich mit der Bestellübersicht") + 3 :] == [
        "  Menüs im Speiseplan: 5, davon bestellt: 2",
        "  Bestellungen in der Übersicht: 3",
        "  In beiden: 1",
        "  Nur im Speiseplan: 1",
        "  Nur in der Übersicht: 2",
        "  Abgeholt laut Speiseplan: 2, laut Übersicht: 1, in beiden: 1",
        "  Abgeholt ohne Bestellung: 1",
        "  Mit Ausgabezeit in der Übersicht: 1",
        "  Unlesbare Einträge: 8",
    ]
    assert not any(str(number) in "".join(lines) for number in range(8001, 8008))
    weeks = [
        request["variables"]
        for request in portal.query_requests
        if "bestelluebersicht" in request["query"]
    ]
    assert weeks == [{"kw": 10, "year": 2026}, {"kw": 11, "year": 2026}]


async def test_overview_missing(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test a portal without the order overview."""
    portal.overview = {10: None}
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert "  Fehler: The answer contains no order overview" in lines
    assert len(portal.login_requests) == 1


async def test_login_fails_after_redirect(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test that the report also contains a request without an answer."""

    async def answer(request: web.Request) -> web.StreamResponse:
        if len(portal.login_requests) > 1:
            assert request.transport is not None
            request.transport.close()
        headers = {"Location": LOGIN_PATH, "Set-Cookie": 'balancer="server/1"'}
        return web.Response(status=307, headers=headers)

    portal.login_handler = answer
    assert not await async_check(create_session(), SETTINGS, _output(lines))
    rest = "mit Sonderzeichen: ja, mit Anführungszeichen: ja"
    assert f"  Anfrage 2: 1 Cookies gesendet, danach geändert: nein, {rest}" in lines


async def test_redirect_of_a_query(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test that a relative target belongs to the path of the request."""
    portal.query_handler = respond(text="", status=302, Location="Login.aspx")
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert "  Zielpfad: /graphql/Login.aspx" in lines


async def test_redirect_hides_ambiguous_names(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test a facility with the name of a technical path."""
    portal.login_handler = respond(text="", status=307, Location="/API/login")
    private: list[str] = []
    settings = replace(SETTINGS, facility="Api", password="login")
    assert not await async_check(create_session(), settings, _output(lines, private))
    assert "  Zielpfad: /<anderer Teil>/login" in lines
    assert private == [f"Weiterleitung nach: {HOST}/API/login"]


async def test_portal_unreachable(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test a portal that does not answer."""
    session = create_session()
    await portal.server.close()
    assert not await async_check(session, SETTINGS, _output(lines))
    assert "  keine auswertbare HTTP-Antwort" in lines


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        (
            respond(status=401),
            "  Fehler: Das Portal lehnt Sitzung oder Berechtigung ab",
        ),
        (
            respond(
                {
                    "errors": [
                        {
                            "message": PORTAL_MESSAGE,
                            "extensions": {"code": "forbidden"},
                        },
                        {"extensions": {"code": "GEHEIMGERICHT"}},
                        {},
                        None,
                    ]
                }
            ),
            "  Fehlercode: FORBIDDEN",
        ),
    ],
)
async def test_plan_fails(
    portal: FakePortal,
    create_session: SessionFactory,
    lines: list[str],
    handler: Handler,
    expected: str,
) -> None:
    """Test that a failing plan causes no second login and no lost session."""
    working_handler = portal.query_handler

    async def fail_for_plan(request: web.Request) -> web.StreamResponse:
        if "meinSpeiseplan" in portal.query_requests[-1]["query"]:
            return await handler(request)
        return await working_handler(request)

    portal.query_handler = fail_for_plan
    portal.person_id = PERSON_ID
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert expected in lines
    assert "  übersprungen, kein Tag im Plan" in lines
    # The session with its cookie still works for the last check.
    assert "  Kennung vorhanden, noch kein Vergleich" in lines
    assert len(portal.login_requests) == 1


async def test_plan_without_login(
    portal: FakePortal, create_session: SessionFactory, lines: list[str]
) -> None:
    """Test the warning about a portal that needs no login, and a missing ID."""
    portal.query_handler = respond({"data": {"meinSpeiseplan": PLAN}})
    assert await async_check(create_session(), SETTINGS, _output(lines))
    assert any("ACHTUNG" in line for line in lines)
    assert "  Fehler: The answer contains no person ID" in lines


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ([], "[]"),
        ([1, None, "secret"], "[int | null | str]"),
        ([{"id": 1}, {"id": None, "path": []}], "[{id: int | null, path?: []}]"),
        ({"Geheimgericht": True}, "{<anderer Name>: bool}"),
    ],
)
def test_describe(value: Any, expected: str) -> None:
    """Test that a structure contains no values."""
    assert describe(value) == expected


def test_settings_hide_personal_data() -> None:
    """Test the representation of the settings."""
    assert not any(value in repr(SETTINGS) for value in PRIVATE[:4])


# Terminal

ANSWERS = [HOST, PROJECT, FACILITY, USERNAME, "", "", "ja"]


def _run(answers: list[str], *, terminal: bool = True) -> int:
    with (
        patch("sys.stdin.isatty", return_value=terminal),
        patch("builtins.input", side_effect=[*answers, EOFError]),
        patch("getpass.getpass", return_value=PASSWORD),
    ):
        return check_portal.main()


@pytest.mark.parametrize(
    ("answers", "terminal", "code"),
    [
        (ANSWERS, False, 2),
        ([f"https://{HOST}"], True, 2),
        ([*ANSWERS[:4], "no date"], True, 2),
        ([*ANSWERS[:5], PASSWORD], True, 2),
        ([*ANSWERS[:-1], "nein"], True, 1),
        (ANSWERS[:2], True, 1),
    ],
)
def test_main_sends_nothing(answers: list[str], terminal: bool, code: int) -> None:
    """Test that invalid input or a missing confirmation sends nothing."""
    with patch.object(MensaMaxClient, "_async_post") as post:
        assert _run(answers, terminal=terminal) == code
    post.assert_not_called()


@pytest.fixture
def restore_logging() -> Iterator[None]:
    """Undo that the script turns off logging."""
    yield
    logging.disable(logging.NOTSET)


@pytest.mark.usefixtures("restore_logging")
@pytest.mark.parametrize(("success", "code"), [(True, 0), (False, 1)])
def test_main(success: bool, code: int, capsys: pytest.CaptureFixture[str]) -> None:
    """Test that the settings reach the check and private values are separate."""

    async def check(
        session: aiohttp.ClientSession, settings: Settings, output: Output
    ) -> bool:
        assert (settings.host, settings.password) == (HOST, PASSWORD)
        assert settings.start.weekday() == 0
        assert settings.comparison == ""
        logging.getLogger("aiohttp.internal").warning(PORTAL_MESSAGE)
        output.private("private value")
        output.report("public value")
        return success

    with patch.object(check_portal, "async_check", check):
        assert _run(ANSWERS) == code
    captured = capsys.readouterr()
    public, _, private = captured.out.partition("=== Ende des Berichts ===")
    assert "public value" in public
    assert "private value" not in public
    assert "private value" in private
    assert PASSWORD not in captured.out + captured.err
    assert PORTAL_MESSAGE not in captured.out + captured.err


@pytest.mark.usefixtures("restore_logging")
def test_main_unexpected_error(capsys: pytest.CaptureFixture[str]) -> None:
    """Test that an unexpected error shows only its type."""
    with patch.object(check_portal, "async_check", side_effect=KeyError(PASSWORD)):
        assert _run(ANSWERS) == 1
    captured = capsys.readouterr()
    assert "Unerwarteter Fehler: KeyError" in captured.out
    assert PASSWORD not in captured.out + captured.err

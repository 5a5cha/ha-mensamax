"""Check how a real MensaMax portal behaves. Read-only.

Run it in a terminal, from the root of the repository:

    uv run python -m scripts.check_portal

The report contains the structure of the answers, but no personal data.
"""

import asyncio
import getpass
import hashlib
import hmac
import logging
import re
import secrets
import sys
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from typing import Any, override

import aiohttp
from yarl import URL

from custom_components.mensamax_plan import api
from custom_components.mensamax_plan.api import (
    DayPlan,
    MensaMaxClient,
    MensaMaxError,
    MensaMaxResponseError,
)

DAYS = 14

# Only known names and codes are shown, everything else could be content.
_KNOWN_NAMES = frozenset(re.findall(r"[A-Za-z]+", api._PLAN_QUERY + api._PERSON_QUERY))
_KNOWN_NAMES |= {
    *("code", "column", "data", "detail", "error", "errors", "extensions"),
    *("instance", "line", "locations", "message", "path", "status", "success"),
    *("text", "title", "token", "traceId", "type"),
}
_KNOWN_CODES = api._SESSION_ERROR_CODES | {
    *("BAD_USER_INPUT", "FORBIDDEN", "INTERNAL_SERVER_ERROR"),
    *("GRAPHQL_PARSE_FAILED", "GRAPHQL_VALIDATION_FAILED"),
}
_COMPARISON_PATTERN = re.compile(r"([0-9a-f]{8})-[0-9a-f]{16}")
_DATE_PATTERN = re.compile(
    r"\d{4}-\d\d-\d\d((?:T[0-9:.]{1,20}(?:Z|[+-][0-9:]{1,6})?)?)"
)

type Report = Callable[[str], None]


@dataclass(frozen=True)
class Output:
    """Where the results go."""

    report: Report  # may be passed on
    private: Report  # only for the user


@dataclass(frozen=True)
class Settings:
    """What the user enters. The representation shows no personal data."""

    host: str
    project: str = field(repr=False)
    facility: str = field(repr=False)
    username: str = field(repr=False)
    password: str = field(repr=False)
    start: date
    comparison: str = field(default="", repr=False)


class SecondLoginError(MensaMaxError):
    """The client wanted to log in again."""


class RecordingClient(MensaMaxClient):
    """Client that keeps the last answer and logs in only once."""

    host = ""
    last_answer: api._Answer | None = None
    login_tried = False

    @override
    async def _async_login(self) -> None:
        # Stop here, before the client clears the cookies of the session.
        if self.login_tried:
            raise SecondLoginError("Second login prevented")
        self.login_tried = True
        await super()._async_login()

    @override
    async def _async_post(
        self, path: str, payload: Mapping[str, Any], token: str | None = None
    ) -> api._Answer:
        self.last_answer = None
        self.last_answer = await super()._async_post(path, payload, token)
        return self.last_answer

    async def async_get_anonymous_plan(self, start: date, end: date) -> api._Answer:
        """Send the plan query without a login."""
        variables = {
            "von": api._portal_time(start, time.min),
            "bis": api._portal_time(end, time(23, 59, 59)),
        }
        return await self._async_post(
            api._GRAPHQL_PATH, {"query": api._PLAN_QUERY, "variables": variables}
        )


def describe(value: Any) -> str:
    """Return the structure of a value without its content."""
    return _describe_all([value])


def _describe_all(values: list[Any]) -> str:
    """Return the common structure of several values."""
    parts: set[str] = set()
    objects: list[dict[str, Any]] = []
    items: list[Any] = []
    for value in values:
        if isinstance(value, dict):
            objects.append(value)
        elif isinstance(value, list):
            items += value
            if not value:
                parts.add("[]")
        else:
            parts.add("null" if value is None else type(value).__name__)
    if objects:
        fields = []
        for name in dict.fromkeys(name for item in objects for name in item):
            present = [item[name] for item in objects if name in item]
            shown = name if name in _KNOWN_NAMES else "<anderer Name>"
            optional = "" if len(present) == len(objects) else "?"
            fields.append(f"{shown}{optional}: {_describe_all(present)}")
        parts.add("{" + ", ".join(fields) + "}")
    if items:
        parts.add(f"[{_describe_all(items)}]")
    return " | ".join(sorted(parts))


def _describe_error(err: MensaMaxError) -> str:
    """Return a line about an error. The client keeps its messages neutral."""
    if isinstance(err, SecondLoginError):
        return "  Fehler: Das Portal lehnt Sitzung oder Berechtigung ab"
    return f"  Fehler: {err}"


def _report_answer(output: Output, client: RecordingClient) -> None:
    """Report the technical parts of the last answer."""
    report = output.report
    answer = client.last_answer
    if answer is None:
        report("  keine auswertbare HTTP-Antwort")
        return
    report(f"  HTTP-Status: {answer.status}")
    if answer.location:
        _report_redirect(output, client.host, answer.location)
    if answer.body is None:
        report("  Inhalt: kein JSON oder null")
        return
    report(f"  Aufbau: {describe(answer.body)}")
    errors = answer.body.get("errors") if isinstance(answer.body, dict) else None
    for error in errors if isinstance(errors, list) else []:
        extensions = error.get("extensions") if isinstance(error, dict) else None
        code = extensions.get("code") if isinstance(extensions, dict) else None
        if isinstance(code, str):
            known = code.upper() in _KNOWN_CODES
            report(f"  Fehlercode: {code.upper() if known else 'unbekannt'}")


def _report_redirect(output: Output, host: str, location: str) -> None:
    """Report if a redirect leaves the host, and tell only the user where to."""
    try:
        target = URL(location).host
    except ValueError:
        output.report("  Weiterleitung: unlesbares Ziel")
        return
    if target is None or target == host.lower():
        output.report("  Weiterleitung: derselbe Host")
    else:
        output.report("  Weiterleitung: anderer Host")
        output.private(f"Weiterleitung nach: {target}")


def _report_login_status(report: Report, answer: api._Answer | None) -> None:
    """Report the status number that the portal uses for a failed login."""
    body = answer.body if answer is not None else None
    status = body.get("status") if isinstance(body, dict) else None
    if isinstance(status, int) and not isinstance(status, bool):
        report(f"  Statuswert der Anmeldung: {status}")


def _raw_entries(answer: api._Answer | None) -> list[Any]:
    """Return the entries of a plan answer, before the client filters them."""
    if answer is None:
        return []
    try:
        return api._extract_plan(api._extract_data(answer))
    except MensaMaxResponseError:
        return []


def _date_formats(entries: list[Any]) -> list[str]:
    """Return the formats of the dates, with the day masked."""
    formats = set()
    for entry in entries:
        text = entry.get("datum") if isinstance(entry, dict) else None
        match = _DATE_PATTERN.fullmatch(text) if isinstance(text, str) else None
        formats.add(f"JJJJ-MM-TT{match[1]}" if match else "unbekanntes Format")
    return sorted(formats)


def _report_days(report: Report, entries: list[Any], plan: dict[date, DayPlan]) -> None:
    """Report how many days have which status."""
    counts = Counter(day.status.value for day in plan.values())
    report(f"  Einträge vom Portal: {len(entries)}, davon verwertet: {len(plan)}")
    for status in api.DayStatus:
        report(f"  {status.value}: {counts[status.value]}")
    if entries:
        report(f"  Format von datum: {', '.join(_date_formats(entries))}")


async def _check_anonymous(
    client: RecordingClient, start: date, end: date, output: Output
) -> None:
    """Report what the portal says without a login."""
    report = output.report
    report("1. Planabfrage ohne Anmeldung")
    try:
        answer = await client.async_get_anonymous_plan(start, end)
    except MensaMaxError as err:
        report(_describe_error(err))
        _report_answer(output, client)
        return
    _report_answer(output, client)
    try:
        entries = api._extract_plan(api._extract_data(answer))
    except api._SessionRejectedError:
        report("  Ergebnis: Client erkennt die fehlende Anmeldung")
    except MensaMaxResponseError:
        report("  Ergebnis: Client meldet eine unbrauchbare Antwort")
    else:
        report("  Ergebnis: ACHTUNG, das Portal liefert einen Plan ohne Anmeldung")
        _report_days(report, entries, api._parse_plan(entries))


async def _check_plan(
    client: RecordingClient, start: date, end: date, output: Output
) -> dict[date, DayPlan] | None:
    """Report the plan of a range. Return None if there is none."""
    try:
        plan = await client.async_get_plan(start, end)
    except MensaMaxError as err:
        output.report(_describe_error(err))
        _report_answer(output, client)
        return None
    _report_answer(output, client)
    _report_days(output.report, _raw_entries(client.last_answer), plan)
    return plan


async def async_check(
    session: aiohttp.ClientSession, settings: Settings, output: Output
) -> bool:
    """Run all checks. Return if the login worked."""
    client = RecordingClient(
        session,
        settings.host,
        settings.project,
        settings.facility,
        settings.username,
        settings.password,
    )
    client.host = settings.host
    report = output.report
    start = settings.start
    end = start + timedelta(days=DAYS - 1)

    await _check_anonymous(client, start, end, output)

    report("2. Anmeldung")
    try:
        await client.async_login()
    except MensaMaxError as err:
        report(_describe_error(err))
        _report_answer(output, client)
        _report_login_status(report, client.last_answer)
        return False
    _report_answer(output, client)
    report(f"  Cookies nach der Anmeldung: {len(session.cookie_jar)}")
    # The client drops its token after an unusable answer. Restoring it keeps
    # the later checks independent without another login.
    token = client._token

    report(f"3. Plan für {DAYS} Tage")
    plan = await _check_plan(client, start, end, output)

    report("4. Plan für einen einzelnen Tag")
    if plan:
        client._token = token
        day = max(plan)
        single = await _check_plan(client, day, day, output)
        if single is not None:
            # Look at the raw answer: the client hides other and unreadable days.
            days = {api._parse_day(entry) for entry in _raw_entries(client.last_answer)}
            report(f"  Gesuchter Tag geliefert: {'ja' if day in days else 'NEIN'}")
            report(
                f"  Weitere Tage geliefert: {'JA' if days - {day, None} else 'nein'}"
            )
    else:
        report("  übersprungen, kein Tag im Plan")

    report("5. Konto-Kennung")
    client._token = token
    try:
        person_id = await client.async_get_person_id()
    except MensaMaxError as err:
        report(_describe_error(err))
        _report_answer(output, client)
    else:
        _report_answer(output, client)
        _compare_person(output, person_id, settings.comparison)
    return True


def _compare_person(output: Output, person_id: str, previous: str) -> None:
    """Compare the account with the one of the previous run.

    The value stays private: with the salt, a numeric ID could be found by
    trying all numbers.
    """
    match = _COMPARISON_PATTERN.fullmatch(previous)
    salt = match[1] if match else secrets.token_hex(4)
    digest = hmac.new(salt.encode(), person_id.encode(), hashlib.sha256).hexdigest()
    value = f"{salt}-{digest[:16]}"
    if match:
        same = value == previous
        output.report(f"  Gleich wie beim ersten Start: {'ja' if same else 'NEIN'}")
    else:
        output.report("  Kennung vorhanden, noch kein Vergleich")
        output.private(f"Vergleichswert für den zweiten Start: {value}")


def _ask_settings() -> Settings:
    """Ask for all settings in the terminal. Raise ValueError if one is invalid."""
    host = input("Portaladresse (nur Hostname, ohne https://): ").strip()
    if not api._HOST_PATTERN.fullmatch(host):
        raise ValueError("Invalid host")
    project = input("Projekt: ").strip()
    facility = input("Einrichtung: ").strip()
    username = input("Benutzername: ").strip()
    password = getpass.getpass("Passwort (wird nicht angezeigt): ")
    today = date.today()  # noqa: DTZ011
    monday = today - timedelta(days=today.weekday())
    text = input(f"Erster Tag, am besten mit Bestellungen (leer = {monday}): ").strip()
    start = date.fromisoformat(text) if text else monday
    comparison = input("Vergleichswert vom ersten Start (leer = keiner): ").strip()
    if comparison and not _COMPARISON_PATTERN.fullmatch(comparison):
        raise ValueError("Invalid comparison value")
    return Settings(host, project, facility, username, password, start, comparison)


async def _async_run(settings: Settings) -> bool:
    """Run the checks with an own session."""
    private: list[str] = []
    try:
        async with aiohttp.ClientSession() as session:
            return await async_check(session, settings, Output(print, private.append))
    finally:
        print("=== Ende des Berichts ===")
        if private:
            print("\nNur für dich, bitte nicht weitergeben:")
            print("\n".join(private))


def main() -> int:
    """Run the script."""
    if not sys.stdin.isatty():
        print("Bitte direkt in einem Terminal starten.")
        return 2
    try:
        try:
            settings = _ask_settings()
        except ValueError:
            print(
                "Eine Eingabe ist ungültig: Portaladresse, Datum oder Vergleichswert."
            )
            print("Nichts gesendet.")
            return 2
        question = f"Jetzt einmal bei {settings.host} anmelden? (ja/nein): "
        if input(question).strip().lower() != "ja":
            print("Abgebrochen, nichts gesendet.")
            return 1
        print("\n=== Bericht ab hier, ohne persönliche Angaben ===")
        # Libraries log parts of invalid answers, like the names of cookies.
        logging.disable()
        return 0 if asyncio.run(_async_run(settings)) else 1
    except KeyboardInterrupt, EOFError:
        print("\nAbgebrochen.")
        return 1
    except Exception as err:  # noqa: BLE001
        # A traceback could contain parts of an answer.
        print(f"Unerwarteter Fehler: {type(err).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

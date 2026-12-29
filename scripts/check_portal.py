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
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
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

# The second view of the orders. The integration does not need it.
_OVERVIEW_QUERY = """
query OrderOverview($kw: Int!, $year: Int!) {
  bestelluebersicht(kw: $kw, year: $year) {
    date
    bestellungen { tblMenueId anzahlAusgegeben ausgabedatum }
  }
}
"""

# Only known names and codes are shown, everything else could be content.
_KNOWN_NAMES = frozenset(
    re.findall(r"[A-Za-z]+", api._PLAN_QUERY + api._PERSON_QUERY + _OVERVIEW_QUERY)
)
_KNOWN_NAMES |= {
    *("code", "column", "data", "detail", "error", "errors", "extensions"),
    *("instance", "line", "locations", "message", "path", "status", "success"),
    *("text", "title", "token", "traceId", "type"),
}
_KNOWN_CODES = api._SESSION_ERROR_CODES | {
    *("BAD_USER_INPUT", "FORBIDDEN", "INTERNAL_SERVER_ERROR"),
    *("GRAPHQL_PARSE_FAILED", "GRAPHQL_VALIDATION_FAILED"),
}
# Parts of a redirect target, in lower case.
_KNOWN_SEGMENTS = frozenset(
    {"account", "api", "auth", "default.aspx", "graphql", "login", "login.aspx"}
)
_PATH_SESSION_PATTERN = re.compile(r"\([^/]*\)")
# Values that aiohttp never puts in quotes.
_PLAIN_COOKIE_PATTERN = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~:-]*")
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


@dataclass(frozen=True)
class LoginRequest:
    """The cookies for the login address before and after a login request."""

    before: dict[str, str] = field(repr=False)
    after: dict[str, str] = field(repr=False)
    quoted: bool  # the portal itself put a value in quotes


class RecordingClient(MensaMaxClient):
    """Client that keeps the last answer and logs in only once."""

    last_path = ""
    last_answer: api._Answer | None = None
    login_tried = False
    login_requests: tuple[LoginRequest, ...] = ()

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
        self.last_path = path
        self.last_answer = None
        before = self._login_cookies()
        try:
            self.last_answer = await super()._async_post(path, payload, token)
        finally:
            if path == api._LOGIN_PATH:
                quoted = any(
                    cookie.coded_value.startswith('"')
                    for cookie in self._session.cookie_jar
                )
                request = LoginRequest(before, self._login_cookies(), quoted)
                self.login_requests += (request,)
        return self.last_answer

    def _login_cookies(self) -> dict[str, str]:
        """Return the cookies that a login request would send."""
        url = self._base_url.with_path(api._LOGIN_PATH)
        cookies = self._session.cookie_jar.filter_cookies(url)
        return {name: cookie.value for name, cookie in cookies.items()}

    async def async_get_anonymous_plan(self, start: date, end: date) -> api._Answer:
        """Send the plan query without a login."""
        variables = {
            "von": api._portal_time(start, time.min),
            "bis": api._portal_time(end, time(23, 59, 59)),
        }
        return await self._async_post(
            api._GRAPHQL_PATH, {"query": api._PLAN_QUERY, "variables": variables}
        )

    async def async_get_overview(self, year: int, week: int) -> list[Any]:
        """Return the entries of the order overview for a week."""
        return await self._async_query(
            _OVERVIEW_QUERY, {"kw": week, "year": year}, _extract_overview
        )


def _extract_overview(data: dict[str, Any]) -> list[Any]:
    """Return the entries of the order overview."""
    entries = data.get("bestelluebersicht")
    if not isinstance(entries, list):
        raise MensaMaxResponseError("The answer contains no order overview")
    return entries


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
        _report_redirect(output, client, answer.location)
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


def _report_redirect(output: Output, client: RecordingClient, location: str) -> None:
    """Report where a redirect leads. Only the user sees unknown parts."""
    source = client._base_url.with_path(client.last_path)
    try:
        target = source.join(URL(location))
        target_host = target.host  # decoded only here, can fail as well
    except ValueError:
        output.report("  Weiterleitung: unlesbares Ziel")
        return
    same_host = target_host == source.host
    output.report(f"  Weiterleitung: {'derselbe' if same_host else 'anderer'} Host")
    if target.scheme != source.scheme or target.port != source.port:
        output.report("  Ziel: ACHTUNG, anderes Protokoll oder anderer Port")
    # A project could be called "api", for example. The other credentials are
    # not compared: a hidden part would show that one of them is equal to it.
    names = (client._credentials["projekt"], client._credentials["einrichtung"])
    known = _KNOWN_SEGMENTS - {name.lower() for name in names}
    segments = target.raw_path.split("/")
    shown = [
        part if not part or part.lower() in known else "<anderer Teil>"
        for part in segments
    ]
    output.report(f"  Zielpfad: {'/'.join(shown)}")
    output.report(
        f"  Ziel mit Parametern: {'ja' if target.raw_query_string else 'nein'}"
    )
    if not same_host or shown != segments:
        # ASP.NET can put the session into the path, as in /(S(...))/.
        path = _PATH_SESSION_PATTERN.sub("(...)", target.raw_path)
        output.private(f"Weiterleitung nach: {target_host or '(ohne Host) '}{path}")


def _report_login_requests(report: Report, client: RecordingClient) -> None:
    """Report how the portal uses cookies at login, without their content."""
    for number, request in enumerate(client.login_requests, 1):
        changed = "ja" if request.after != request.before else "nein"
        special = any(
            not _PLAIN_COOKIE_PATTERN.fullmatch(value)
            for value in request.after.values()
        )
        report(
            f"  Anfrage {number}: {len(request.before)} Cookies gesendet, "
            f"danach geändert: {changed}, "
            f"mit Sonderzeichen: {'ja' if special else 'nein'}, "
            f"mit Anführungszeichen: {'ja' if request.quoted else 'nein'}"
        )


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


type MenuKey = tuple[date, str]


@dataclass
class Orders:
    """Days and menu IDs from one of the two views. They stay out of the report."""

    menus: set[MenuKey] = field(default_factory=set, repr=False)
    ordered: set[MenuKey] = field(default_factory=set, repr=False)
    picked_up: set[MenuKey] = field(default_factory=set, repr=False)
    timed: set[MenuKey] = field(default_factory=set, repr=False)
    unreadable: int = 0


def _is_positive(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _parse_day(text: Any) -> date | None:
    """Return the day of a time, also if it has no time zone."""
    if (day := api._parse_day({"datum": text})) is not None:
        return day
    try:
        return datetime.fromisoformat(text).date() if isinstance(text, str) else None
    except ValueError:
        return None


def _collect_menus(
    orders: Orders,
    entries: list[Any],
    start: date,
    end: date,
    names: tuple[str, str, str],
) -> Iterator[tuple[MenuKey, dict[str, Any]]]:
    """Yield the menus from start to end, count everything unreadable.

    The names are those of the fields for the day, the list and the menu ID.
    """
    day_name, list_name, id_name = names
    for entry in entries:
        day = _parse_day(entry.get(day_name)) if isinstance(entry, dict) else None
        if day is None:
            orders.unreadable += 1
            continue
        if not start <= day <= end:
            continue
        items = entry.get(list_name, False)
        if items is not None and not isinstance(items, list):
            orders.unreadable += 1
            continue
        for item in items or []:
            if isinstance(item, dict) and item.get(id_name) is not None:
                key = (day, str(item[id_name]))
                orders.menus.add(key)
                yield key, item
            else:
                orders.unreadable += 1


def _plan_orders(entries: list[Any], start: date, end: date) -> Orders:
    """Return the orders in the raw entries of the meal plan."""
    orders = Orders()
    names = ("datum", "menues", "id")
    for key, menu in _collect_menus(orders, entries, start, end, names):
        order = menu.get("meineBestellung")
        if order is None:
            continue
        # The client does not use a day with such an order either.
        if api._parse_order_count(menu) is None:
            orders.unreadable += 1
            continue
        if _is_positive(order.get("anzahl")):
            orders.ordered.add(key)
        if _is_positive(order.get("anzahlAusgegeben")):
            orders.picked_up.add(key)
    return orders


def _overview_orders(entries: list[Any], start: date, end: date) -> Orders:
    """Return the orders in the raw entries of the order overview."""
    orders = Orders()
    names = ("date", "bestellungen", "tblMenueId")
    for key, item in _collect_menus(orders, entries, start, end, names):
        orders.ordered.add(key)
        if _is_positive(item.get("anzahlAusgegeben")):
            orders.picked_up.add(key)
        time_text = item.get("ausgabedatum")
        if _parse_day(time_text) is not None and "T" in str(time_text):
            orders.timed.add(key)
    return orders


async def _check_overview(
    client: RecordingClient,
    start: date,
    end: date,
    plan_entries: list[Any],
    output: Output,
) -> None:
    """Compare the meal plan with the order overview of the same days."""
    report = output.report
    weeks = {
        (start + timedelta(days=offset)).isocalendar()[:2]
        for offset in range((end - start).days + 1)
    }
    entries: list[Any] = []
    for year, week in sorted(weeks):
        try:
            entries += await client.async_get_overview(year, week)
        except MensaMaxError as err:
            report(_describe_error(err))
            _report_answer(output, client)
            return
    report(f"  Aufbau: {describe(entries)}")
    if entries:
        texts = [
            {"datum": entry.get("date") if isinstance(entry, dict) else None}
            for entry in entries
        ]
        report(f"  Format von date: {', '.join(_date_formats(texts))}")
    plan = _plan_orders(plan_entries, start, end)
    overview = _overview_orders(entries, start, end)
    report(
        f"  Menüs im Speiseplan: {len(plan.menus)}, davon bestellt: {len(plan.ordered)}"
    )
    report(f"  Bestellungen in der Übersicht: {len(overview.ordered)}")
    report(f"  In beiden: {len(plan.ordered & overview.ordered)}")
    report(f"  Nur im Speiseplan: {len(plan.ordered - overview.ordered)}")
    report(f"  Nur in der Übersicht: {len(overview.ordered - plan.ordered)}")
    report(
        f"  Abgeholt laut Speiseplan: {len(plan.picked_up)}, "
        f"laut Übersicht: {len(overview.picked_up)}, "
        f"in beiden: {len(plan.picked_up & overview.picked_up)}"
    )
    report(f"  Abgeholt ohne Bestellung: {len(plan.picked_up - plan.ordered)}")
    report(f"  Mit Ausgabezeit in der Übersicht: {len(overview.timed)}")
    if unreadable := plan.unreadable + overview.unreadable:
        report(f"  Unlesbare Einträge: {unreadable}")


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
        _report_login_requests(report, client)
        report(f"  Cookies nach der Anmeldung: {len(session.cookie_jar)}")
        return False
    _report_answer(output, client)
    _report_login_requests(report, client)
    report(f"  Cookies nach der Anmeldung: {len(session.cookie_jar)}")
    # The client drops its token after an unusable answer. Restoring it keeps
    # the later checks independent without another login.
    token = client._token

    report(f"3. Plan für {DAYS} Tage")
    plan = await _check_plan(client, start, end, output)
    plan_entries = _raw_entries(client.last_answer)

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

    report("6. Vergleich mit der Bestellübersicht")
    if plan is None:
        report("  übersprungen, kein Plan")
    else:
        client._token = token
        await _check_overview(client, start, end, plan_entries, output)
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
        async with aiohttp.ClientSession(cookie_jar=api.create_cookie_jar()) as session:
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

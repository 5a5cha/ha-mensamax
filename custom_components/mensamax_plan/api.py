"""Read-only client for the MensaMax portal.

This module does not import Home Assistant, so it can become a library later.
"""

import asyncio
import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from enum import StrEnum
from http import HTTPStatus
from typing import Any, Final
from zoneinfo import ZoneInfo

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

_LOGIN_PATH: Final = "/graphql/auth/login"
_GRAPHQL_PATH: Final = "/graphql/"
_TIMEOUT: Final = aiohttp.ClientTimeout(total=30)
# Far more than a plan of two weeks needs. This is the size after decompression.
_MAX_ANSWER_SIZE: Final = 5 * 1024 * 1024

# Meal days are calendar days at the school, whatever time zone the caller uses.
_PORTAL_TIME_ZONE: Final = ZoneInfo("Europe/Berlin")

# The last label must start with a letter, which rules out IP addresses.
_HOST_PATTERN: Final = re.compile(
    r"(?=.{1,253}\Z)"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?",
    re.IGNORECASE | re.ASCII,
)
_TOKEN_PATTERN: Final = re.compile(r"[\x21-\x7e]+")

# Any other HTTP status says something about the server, not the credentials.
_LOGIN_ANSWER_STATUSES: Final = frozenset(
    {
        HTTPStatus.OK,
        HTTPStatus.BAD_REQUEST,
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
    }
)

# Error codes of common GraphQL servers, in case the portal uses one of them.
_SESSION_ERROR_CODES: Final = frozenset(
    {
        "ACCESS_DENIED",
        "AUTH_NOT_AUTHENTICATED",
        "AUTH_NOT_AUTHORIZED",
        "UNAUTHENTICATED",
    }
)

_PERSON_QUERY: Final = "query { meineDaten { personId } }"
_PLAN_QUERY: Final = """
query MealPlan($von: DateTime!, $bis: DateTime!) {
  meinSpeiseplan(von: $von, bis: $bis) {
    datum
    menues {
      id
      reihenfolge
      meinSpeiseplanShow
      menuegruppe { bezeichnung }
      hauptspeisen { bezeichnung }
      meineBestellung { anzahl anzahlAusgegeben }
    }
  }
}
"""

_PICKUP_QUERY: Final = """
query Pickups($kw: Int!, $year: Int!) {
  bestelluebersicht(kw: $kw, year: $year) {
    bestellungen { tblMenueId ausgabedatum }
  }
}
"""


class MensaMaxError(Exception):
    """Base class for all errors of this client."""


class MensaMaxConnectionError(MensaMaxError):
    """The portal cannot be reached."""


class MensaMaxResponseError(MensaMaxError):
    """The portal sent an answer that cannot be used."""


class MensaMaxAuthError(MensaMaxError):
    """The portal rejected the credentials."""


class _SessionRejectedError(MensaMaxResponseError):
    """The portal rejected a query because of the session."""


class DayStatus(StrEnum):
    """Order status of a day."""

    ORDERED = "ordered"
    NOT_ORDERED = "not_ordered"
    NO_OFFER = "no_offer"


@dataclass(frozen=True, slots=True)
class OrderedMeal:
    """A menu that is ordered. The portal may leave out either name."""

    dish: str | None
    menu: str | None
    picked_up: bool | None  # None if the portal does not say
    picked_up_at: datetime | None = None  # see async_add_pickup_times
    menu_id: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class DayPlan:
    """What the portal says about one day."""

    day: date
    status: DayStatus
    meals: tuple[OrderedMeal, ...] = ()


@dataclass(frozen=True, slots=True)
class _Answer:
    """The parts of an HTTP response the client looks at."""

    status: int
    location: str
    body: Any  # None if the body is not JSON


def create_cookie_jar() -> aiohttp.CookieJar:
    """Return the cookie jar for the session of a client.

    By default, aiohttp puts values with characters like "=" or "/" in quotes.
    A load balancer may not recognize its cookie then.
    """
    return aiohttp.CookieJar(quote_cookie=False)


class MensaMaxClient:
    """Client for one account.

    The session must belong to this client alone: the portal may identify the
    account by a cookie, and every login clears the cookies of the session.
    Create it with the jar from create_cookie_jar().
    """

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        session: aiohttp.ClientSession,
        host: str,
        project: str,
        facility: str,
        username: str,
        password: str,
    ) -> None:
        """Initialize the client. Raise ValueError if host is not a hostname."""
        if not _HOST_PATTERN.fullmatch(host):
            # The value is left out: it could contain credentials.
            raise ValueError("The host must be a plain hostname")
        self._session = session
        self._base_url = URL.build(scheme="https", host=host)
        self._credentials = {
            "projekt": project,
            "einrichtung": facility,
            "benutzername": username,
            "passwort": password,
        }
        # One request at a time: a late answer to an old session could otherwise
        # replace the cookies of a new one.
        self._lock = asyncio.Lock()
        self._token: str | None = None
        self._credentials_rejected = False

    async def async_login(self) -> None:
        """Log in, even if there is a session already."""
        async with self._lock:
            await self._async_login()

    async def async_get_person_id(self) -> str:
        """Return the identifier of the account."""
        return await self._async_query(_PERSON_QUERY, {}, _extract_person_id)

    async def async_get_plan(self, start: date, end: date) -> dict[date, DayPlan]:
        """Return the plan from start to end, both included.

        Days that the portal leaves out or that cannot be read are missing.
        """
        if start > end:
            raise ValueError("start must not be after end")
        entries = await self._async_query(
            _PLAN_QUERY,
            {
                "von": _portal_time(start, time.min),
                "bis": _portal_time(end, time(23, 59, 59)),
            },
            _extract_plan,
        )
        return {
            day: plan
            for day, plan in _parse_plan(entries).items()
            if start <= day <= end
        }

    async def async_add_pickup_times(
        self, plan: Mapping[date, DayPlan]
    ) -> dict[date, DayPlan]:
        """Return the plan with the time of each pickup, if the portal has one.

        This takes one query for each calendar week with a pickup.
        """
        weeks = {
            day.isocalendar()[:2]
            for day, day_plan in plan.items()
            if any(meal.picked_up for meal in day_plan.meals)
        }
        # Placeholders like the year 1 match no day of the plan.
        times: dict[tuple[date, str | None], datetime] = {}
        for year, week in sorted(weeks):
            # The plan was just loaded, so a new login would not help here.
            async with self._lock:
                pickups = await self._async_execute(
                    _PICKUP_QUERY, {"kw": week, "year": year}, _extract_pickup_times
                )
            for menu_id, moment in pickups:
                key = (moment.date(), menu_id)
                times[key] = min(moment, times.get(key, moment))
        return {
            day: replace(
                day_plan,
                meals=tuple(
                    replace(meal, picked_up_at=times.get((day, meal.menu_id)))
                    if meal.picked_up
                    else meal
                    for meal in day_plan.meals
                ),
            )
            for day, day_plan in plan.items()
        }

    async def _async_login(self) -> None:
        """Log in. The caller must hold the lock."""
        if self._credentials_rejected:
            # Repeated attempts could lock the account.
            raise MensaMaxAuthError("The portal rejected the credentials before")
        self._token = None
        # An old cookie could make the portal reject the new session as well.
        self._session.cookie_jar.clear()

        answer = await self._async_post(_LOGIN_PATH, self._credentials)
        if self._is_assigned_to_server(answer):
            answer = await self._async_post(_LOGIN_PATH, self._credentials)
        if answer.status not in _LOGIN_ANSWER_STATUSES:
            raise MensaMaxResponseError(
                f"Unexpected HTTP status {answer.status} at login"
            )
        body = answer.body if isinstance(answer.body, dict) else {}
        status = body.get("status")
        text = body.get("text")
        if (
            not isinstance(status, int)
            or isinstance(status, bool)
            or not isinstance(text, str)
        ):
            raise MensaMaxResponseError("Unexpected answer at login")
        if status != 0:
            self._credentials_rejected = True
            raise MensaMaxAuthError("The portal rejected the credentials")
        if answer.status != HTTPStatus.OK or not _TOKEN_PATTERN.fullmatch(text):
            raise MensaMaxResponseError("The login answer contains no usable token")
        self._token = text

    def _is_assigned_to_server(self, answer: _Answer) -> bool:
        """Return if the login must be sent once more to the same address.

        The load balancer of the portal answers the first login with a cookie
        for the responsible server and a redirect to the unchanged address.
        """
        if not answer.location or answer.status not in (
            HTTPStatus.TEMPORARY_REDIRECT,
            HTTPStatus.PERMANENT_REDIRECT,
        ):
            return False
        url = self._base_url.with_path(_LOGIN_PATH)
        try:
            target = url.join(URL(answer.location))
            if target.explicit_port == url.port:
                target = target.with_port(None)  # the same address without :443
        except ValueError:
            return False
        # Without a cookie, the answer would be the same again.
        return target == url and bool(self._session.cookie_jar.filter_cookies(url))

    async def _async_query[T](
        self,
        query: str,
        variables: Mapping[str, str | int],
        extract: Callable[[dict[str, Any]], T],
    ) -> T:
        """Run a query, with one new login if the portal rejects an old session."""
        async with self._lock:
            had_session = self._token is not None
            try:
                return await self._async_execute(query, variables, extract)
            except _SessionRejectedError:
                if not had_session:
                    # The login just happened, another one would not help.
                    raise
                _LOGGER.debug("The portal rejected the session, logging in again")
            return await self._async_execute(query, variables, extract)

    async def _async_execute[T](
        self,
        query: str,
        variables: Mapping[str, str | int],
        extract: Callable[[dict[str, Any]], T],
    ) -> T:
        """Run a query once. The caller must hold the lock."""
        if self._token is None:
            await self._async_login()
        assert self._token is not None  # noqa: S101
        try:
            answer = await self._async_post(
                _GRAPHQL_PATH, {"query": query, "variables": variables}, self._token
            )
            return extract(_extract_data(answer))
        except MensaMaxResponseError:
            # Even an unclear answer may come from an expired session, so the
            # next query starts with a login.
            self._token = None
            raise

    async def _async_post(
        self, path: str, payload: Mapping[str, Any], token: str | None = None
    ) -> _Answer:
        """Send a request to the portal.

        The original exceptions are not chained: they can hold request headers
        and parts of the response.
        """
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        error: MensaMaxError
        try:
            async with self._session.post(
                self._base_url.with_path(path),
                json=payload,
                headers=headers,
                allow_redirects=False,
                raise_for_status=False,
                timeout=_TIMEOUT,
            ) as response:
                content = await _read_limited(response)
                return _Answer(
                    status=response.status,
                    location=response.headers.get("Location", ""),
                    body=_parse_json(content),
                )
        except aiohttp.ClientResponseError, aiohttp.ClientPayloadError:
            error = MensaMaxResponseError("The portal sent an invalid HTTP response")
        except TimeoutError:
            error = MensaMaxConnectionError("The portal did not answer in time")
        except aiohttp.ClientError as err:
            error = MensaMaxConnectionError(
                f"Cannot reach the portal ({type(err).__name__})"
            )
        except ValueError:  # after ClientError, some of those are both
            # Sessions of Home Assistant parse the target of a redirect.
            error = MensaMaxResponseError("The portal sent an invalid redirect")
        raise error


def _portal_time(day: date, at: time) -> str:
    """Return a time on a day at the school in ISO format."""
    return datetime.combine(day, at, _PORTAL_TIME_ZONE).isoformat()


async def _read_limited(response: aiohttp.ClientResponse) -> bytes:
    """Return the body, but do not let the portal fill the memory."""
    content = bytearray()
    async for chunk in response.content.iter_any():
        content += chunk
        if len(content) > _MAX_ANSWER_SIZE:
            raise MensaMaxResponseError("The answer of the portal is too long")
    return bytes(content)


def _is_unicode(text: str) -> bool:
    """Return if Home Assistant can store the text.

    JSON may contain halves of surrogate pairs, which UTF-8 does not allow.
    """
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def _parse_json(content: bytes) -> Any:
    """Return the parsed content, or None if it is not JSON."""
    try:
        return json.loads(content)
    except ValueError, RecursionError:
        return None


def _extract_data(answer: _Answer) -> dict[str, Any]:
    """Return the data of a GraphQL answer."""
    body = answer.body if isinstance(answer.body, dict) else {}
    errors = body.get("errors")
    if _is_session_rejected(answer, errors):
        raise _SessionRejectedError("The portal rejected the session")
    if answer.status != HTTPStatus.OK:
        raise MensaMaxResponseError(f"Unexpected HTTP status {answer.status}")
    # Partial data is not used: an order that failed to load would look like
    # a day without an order.
    if errors:
        raise MensaMaxResponseError("The portal reported an error for the query")
    data = body.get("data")
    if not isinstance(data, dict):
        raise MensaMaxResponseError("The answer contains no data")
    return data


def _extract_person_id(data: dict[str, Any]) -> str:
    """Return the identifier of the account."""
    person = data.get("meineDaten")
    person_id = person.get("personId") if isinstance(person, dict) else None
    if isinstance(person_id, int | str) and not isinstance(person_id, bool):
        text = str(person_id).strip()
        # An empty value or 0 would make different accounts look the same.
        if text not in ("", "0") and _is_unicode(text):
            return text
    raise MensaMaxResponseError("The answer contains no person ID")


def _extract_plan(data: dict[str, Any]) -> list[Any]:
    """Return the entries of the meal plan."""
    entries = data.get("meinSpeiseplan")
    if not isinstance(entries, list):
        raise MensaMaxResponseError("The answer contains no meal plan")
    return entries


def _extract_pickup_times(data: dict[str, Any]) -> list[tuple[str, datetime]]:
    """Return menu IDs with a pickup time, without those that cannot be read."""
    entries = data.get("bestelluebersicht")
    if not isinstance(entries, list):
        raise MensaMaxResponseError("The answer contains no order overview")
    pickups: list[tuple[str, datetime]] = []
    for entry in entries:
        orders = entry.get("bestellungen") if isinstance(entry, dict) else None
        for order in orders if isinstance(orders, list) else []:
            if not isinstance(order, dict):
                continue
            menu_id = _parse_menu_id(order.get("tblMenueId"))
            moment = _parse_time(order.get("ausgabedatum"))
            if menu_id is not None and moment is not None:
                pickups.append((menu_id, moment))
    return pickups


def _is_session_rejected(answer: _Answer, errors: Any) -> bool:
    """Return if the portal wants a new login."""
    if answer.status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return True
    if HTTPStatus.MULTIPLE_CHOICES <= answer.status < HTTPStatus.BAD_REQUEST:
        path = answer.location.partition("?")[0]
        return path.rpartition("/")[2].lower() == "login.aspx"
    if not isinstance(errors, list):
        return False
    if answer.status == HTTPStatus.INTERNAL_SERVER_ERROR and any(
        isinstance(error, dict) for error in errors
    ):
        # This is how the portal answers a query without a login. The error has
        # no known code, so other failures cause one needless login as well.
        return True
    return any(
        isinstance(error, dict)
        and isinstance(extensions := error.get("extensions"), dict)
        and isinstance(code := extensions.get("code"), str)
        and code.upper() in _SESSION_ERROR_CODES
        for error in errors
    )


def _parse_plan(entries: list[Any]) -> dict[date, DayPlan]:
    """Return the days that can be read."""
    plans: dict[date, DayPlan | None] = {}
    unreadable = 0
    for entry in entries:
        day = _parse_day(entry)
        if day is None:
            unreadable += 1
            continue
        # Two entries for one day contradict each other: use neither.
        plan = None if day in plans else _parse_menus(day, entry.get("menues", False))
        plans[day] = plan
        unreadable += plan is None
    if unreadable:
        _LOGGER.debug("Ignored %d unreadable entries in the meal plan", unreadable)
    return {day: plan for day, plan in plans.items() if plan is not None}


def _parse_day(entry: Any) -> date | None:
    """Return the calendar day of an entry, or None if it cannot be read."""
    if not isinstance(entry, dict) or not isinstance(entry.get("datum"), str):
        return None
    try:
        moment = datetime.fromisoformat(entry["datum"])
        if moment.tzinfo is None:
            return None
        return moment.astimezone(_PORTAL_TIME_ZONE).date()
    except ValueError, OverflowError:
        return None


def _parse_menus(day: date, menus: Any) -> DayPlan | None:
    """Return the plan of a day, or None if its status is not certain."""
    if menus is None:
        # Seen in the holidays. Other days without meals have an empty list.
        return DayPlan(day, DayStatus.NO_OFFER)
    if not isinstance(menus, list):
        return None
    offered = False
    ordered: list[dict[str, Any]] = []
    for menu in menus:
        if not isinstance(menu, dict):
            return None
        visible = menu.get("meinSpeiseplanShow")
        count = _parse_order_count(menu)
        if not isinstance(visible, bool) or count is None:
            return None
        offered = offered or visible
        if count > 0:
            ordered.append(menu)

    if ordered:
        ordered.sort(key=_sort_key)
        meals = tuple(
            OrderedMeal(
                dish=_join_names(menu.get("hauptspeisen")),
                menu=_join_names([menu.get("menuegruppe")]),
                picked_up=_parse_picked_up(menu["meineBestellung"]),
                menu_id=_parse_menu_id(menu.get("id")),
            )
            for menu in ordered
        )
        return DayPlan(day, DayStatus.ORDERED, meals)
    return DayPlan(day, DayStatus.NOT_ORDERED if offered else DayStatus.NO_OFFER)


def _parse_order_count(menu: dict[str, Any]) -> int | None:
    """Return how often a menu is ordered, or None if that cannot be read."""
    if "meineBestellung" not in menu:
        return None
    order = menu["meineBestellung"]
    if order is None:
        return 0
    count = order.get("anzahl") if isinstance(order, dict) else None
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None
    return count


def _parse_menu_id(value: Any) -> str | None:
    """Return the ID of a menu as text."""
    if isinstance(value, int | str) and not isinstance(value, bool):
        return str(value) or None
    return None


def _parse_time(text: Any) -> datetime | None:
    """Return a time, at the school if it has no time zone."""
    if not isinstance(text, str) or "T" not in text:
        return None
    try:
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=_PORTAL_TIME_ZONE)
        return moment.astimezone(_PORTAL_TIME_ZONE)
    except ValueError, OverflowError:
        return None


def _parse_picked_up(order: dict[str, Any]) -> bool | None:
    """Return if at least one of the ordered meals was handed out."""
    count = order.get("anzahlAusgegeben")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None
    return count > 0


def _sort_key(menu: dict[str, Any]) -> float:
    """Return the position of a menu, last if the portal gives none."""
    position = menu.get("reihenfolge")
    if not isinstance(position, int) or isinstance(position, bool):
        return float("inf")
    return position


def _join_names(items: Any) -> str | None:
    """Return the names of the items, or None if there are none."""
    if not isinstance(items, list):
        return None
    names = [
        " ".join(name.split())
        for item in items
        if isinstance(item, dict)
        and isinstance(name := item.get("bezeichnung"), str)
        and _is_unicode(name)
    ]
    return ", ".join(name for name in names if name) or None

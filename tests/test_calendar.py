"""Test the calendar."""

from datetime import date, datetime, timedelta
from http import HTTPStatus
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.calendar import DOMAIN as CALENDAR_DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.mensamax_plan.const import DOMAIN

from .portal import PORTAL_MESSAGE, PROJECT, FakePortal, entry, menu, respond

BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture(autouse=True)
async def wednesday(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Start on a Wednesday at noon, in a German system."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.config.language = "de"
    freezer.move_to(datetime(2026, 3, 4, 12, tzinfo=BERLIN))


def _day(day: date, *menus: Any) -> dict[str, Any]:
    moment = datetime(day.year, day.month, day.day, tzinfo=BERLIN)
    return entry(moment.isoformat(), *menus)


def _plan(start: date, days: int, orders: dict[date, list[Any]]) -> list[Any]:
    """Return a plan without gaps."""
    return [
        _day(day, *orders.get(day, []))
        for day in (start + timedelta(days=index) for index in range(days))
    ]


async def _set_up(hass: HomeAssistant, config_entry: MockConfigEntry) -> str:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        CALENDAR_DOMAIN, DOMAIN, f"{PROJECT}_4711_meals"
    )
    assert entity_id is not None
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> State:
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def _get_events(
    hass: HomeAssistant, entity_id: str, start: str, end: str
) -> list[tuple[str, str, str | None]]:
    """Return start, summary and description of the events."""
    answer = await hass.services.async_call(
        CALENDAR_DOMAIN,
        "get_events",
        {
            "entity_id": entity_id,
            "start_date_time": f"{start} 00:00:00",
            "end_date_time": f"{end} 00:00:00",
        },
        blocking=True,
        return_response=True,
    )
    assert answer is not None
    calendar: Any = answer[entity_id]
    return [
        (event["start"], event["summary"], event.get("description"))
        for event in calendar["events"]
    ]


async def test_current_weeks(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test the texts of the events, without another request."""
    integration.plan = _plan(
        date(2026, 3, 2),
        14,
        {
            date(2026, 3, 2): [menu("Nudeln", ordered=1, issued=1)],
            date(2026, 3, 3): [menu("Reis", ordered=1), menu("Fisch", position=2)],
            date(2026, 3, 4): [menu("Suppe", ordered=1)],
            date(2026, 3, 5): [
                menu("Salat", name="", ordered=1),
                menu(None, name="Menü 2", ordered=1, position=2),
            ],
            date(2026, 3, 6): [menu(None, name="", ordered=1)],
            date(2026, 3, 9): [menu("Nicht bestellt")],
        },
    )
    integration.overview = {
        10: [
            {
                "bestellungen": [
                    {"tblMenueId": 1, "ausgabedatum": "2026-03-02T12:34:00+01:00"}
                ]
            }
        ]
    }
    entity_id = await _set_up(hass, config_entry)
    requests = len(integration.query_requests)
    assert await _get_events(hass, entity_id, "2026-03-02", "2026-03-16") == [
        ("2026-03-02", "Nudeln", "Menü 1\nAbgeholt um: 12:34"),
        ("2026-03-03", "Reis", "Menü 1\nAbgeholt: Nein"),
        ("2026-03-04", "Suppe", "Menü 1"),
        ("2026-03-05", "Salat", None),
        ("2026-03-05", "Menü 2", "Menü 2"),
        ("2026-03-06", "Bestellt", None),
    ]
    # The end is not included.
    assert await _get_events(hass, entity_id, "2026-03-03", "2026-03-04") == [
        ("2026-03-03", "Reis", "Menü 1\nAbgeholt: Nein"),
    ]
    assert len(integration.query_requests) == requests

    # The texts are missing for a moment when the language changes.
    with patch(
        "custom_components.mensamax_plan.calendar.async_get_cached_translations",
        return_value={},
    ):
        assert len(await _get_events(hass, entity_id, "2026-03-02", "2026-03-16")) == 6


async def test_other_range(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test past and future meals, with short queries that cover all days."""
    integration.plan = _plan(
        date(2026, 1, 25),
        71,
        {
            date(2026, 1, 25): [menu("Zu früh", ordered=1)],
            date(2026, 1, 26): [menu("Erstes", ordered=1, issued=1)],
            date(2026, 2, 8): [menu("Ende", ordered=1)],
            date(2026, 2, 9): [menu("Anfang", ordered=1)],
            date(2026, 3, 27): [menu("Letztes", ordered=1)],
            date(2026, 3, 28): [menu("Zu spät", ordered=1)],
        },
    )
    entity_id = await _set_up(hass, config_entry)
    integration.query_requests.clear()
    assert await _get_events(hass, entity_id, "2026-01-26", "2026-03-28") == [
        ("2026-01-26", "Erstes", "Menü 1\nAbgeholt: Ja"),
        ("2026-02-08", "Ende", "Menü 1\nAbgeholt: Nein"),
        ("2026-02-09", "Anfang", "Menü 1\nAbgeholt: Nein"),
        ("2026-03-27", "Letztes", "Menü 1"),
    ]
    ranges = [
        (request["variables"]["von"][:10], request["variables"]["bis"][:10])
        for request in integration.query_requests
        if "von" in request["variables"]
    ]
    assert ranges == [
        ("2026-01-26", "2026-02-08"),
        ("2026-02-09", "2026-02-22"),
        ("2026-02-23", "2026-03-08"),
        ("2026-03-09", "2026-03-22"),
        ("2026-03-23", "2026-03-27"),
    ]
    assert len(integration.login_requests) == 1


async def test_state(
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that the state shows the meal of today or the next one."""
    integration.plan = _plan(
        date(2026, 3, 2),
        14,
        {
            date(2026, 3, 3): [menu("Gestern", ordered=1)],
            date(2026, 3, 5): [menu("Morgen", ordered=1)],
        },
    )
    entity_id = await _set_up(hass, config_entry)
    state = _state(hass, entity_id)
    assert state.state == "off"
    assert state.attributes["message"] == "Morgen"
    assert state.attributes["all_day"] is True

    for day, expected in ((5, "on"), (6, "off")):
        moment = datetime(2026, 3, day, tzinfo=BERLIN)
        freezer.move_to(moment)
        async_fire_time_changed(hass, moment)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _state(hass, entity_id).state == expected
    assert "message" not in _state(hass, entity_id).attributes


async def test_failure(
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
) -> None:
    """Test that a failure is an error and not an empty calendar."""
    integration.plan = _plan(
        date(2026, 3, 2), 14, {date(2026, 3, 4): [menu(ordered=1)]}
    )
    assert await async_setup_component(hass, "http", {})
    entity_id = await _set_up(hass, config_entry)
    http = await hass_client()
    integration.query_handler = respond(text=PORTAL_MESSAGE)

    async def get(start: str, end: str) -> tuple[int, str]:
        response = await http.get(
            f"/api/calendars/{entity_id}",
            params={"start": f"{start}T00:00:00Z", "end": f"{end}T00:00:00Z"},
        )
        return response.status, await response.text()

    status, text = await get("2026-02-01", "2026-03-01")
    assert status == HTTPStatus.INTERNAL_SERVER_ERROR
    assert PORTAL_MESSAGE not in text

    # The data of the current weeks is used only until an update fails.
    status, text = await get("2026-03-03", "2026-03-05")
    assert status == HTTPStatus.OK
    assert "Nudeln" in text
    for hour in ("00", "12"):
        moment = f"2026-03-04T{hour}:00:00+01:00"
        response = await http.get(
            f"/api/calendars/{entity_id}", params={"start": moment, "end": moment}
        )
        assert await response.json() == []
    await config_entry.runtime_data.async_refresh()
    status, text = await get("2026-03-03", "2026-03-05")
    assert status == HTTPStatus.INTERNAL_SERVER_ERROR


async def test_password_changed(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test that a rejected login asks the user once, without more attempts."""
    entity_id = await _set_up(hass, config_entry)
    integration.expire_session()
    integration.login_handler = respond({"status": 3, "text": ""})
    for _ in range(2):
        with pytest.raises(HomeAssistantError):
            await _get_events(hass, entity_id, "2026-01-01", "2026-01-05")
        await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    assert len(integration.login_requests) == 2
    assert _state(hass, entity_id).state == STATE_UNAVAILABLE


@pytest.mark.parametrize("regular_update", [True, False])
async def test_pauses(
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    regular_update: bool,
) -> None:
    """Test growing pauses while the portal has a problem."""
    entity_id = await _set_up(hass, config_entry)
    working_handler = integration.query_handler
    integration.query_handler = respond(text="<html></html>")
    integration.query_requests.clear()

    async def fail(key: str, requests: int) -> None:
        with pytest.raises(HomeAssistantError) as error:
            await _get_events(hass, entity_id, "2026-01-01", "2026-01-05")
        assert error.value.translation_key == key
        assert len(integration.query_requests) == requests

    await fail("invalid_response", 1)
    await fail("invalid_response", 2)  # the first retry is free
    requests = 2
    for minutes in (1, 5, 15, 15):
        freezer.tick(minutes * 60 - 1)
        await fail("calendar_paused", requests)
        freezer.tick(2)
        requests += 1
        await fail("invalid_response", requests)

    integration.query_handler = working_handler
    await fail("calendar_paused", requests)
    if regular_update:
        # It does not wait, and it shows that the portal works again.
        await config_entry.runtime_data.async_refresh()
        assert config_entry.runtime_data.last_update_success
    else:
        freezer.tick(15 * 60 + 1)
    for _ in range(2):
        assert await _get_events(hass, entity_id, "2026-01-01", "2026-01-05") == []

    # The count starts again.
    integration.query_handler = respond(text="<html></html>")
    integration.query_requests.clear()
    await fail("invalid_response", 1)
    await fail("invalid_response", 2)
    await fail("calendar_paused", 2)


async def test_range_too_long(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test that a very long range does not flood the portal."""
    entity_id = await _set_up(hass, config_entry)
    requests = len(integration.query_requests)
    with pytest.raises(HomeAssistantError) as error:
        await _get_events(hass, entity_id, "2025-01-01", "2026-01-03")
    assert error.value.translation_key == "range_too_long"
    assert len(integration.query_requests) == requests
    assert await _get_events(hass, entity_id, "2025-01-01", "2026-01-02") == []

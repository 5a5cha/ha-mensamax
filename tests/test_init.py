"""Test the setup, the updates and the sensors."""

import logging
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.mensamax_plan.const import DOMAIN
from custom_components.mensamax_plan.coordinator import RETRY_INTERVAL, UPDATE_INTERVAL

from .conftest import ENTRY_DATA
from .portal import (
    FACILITY,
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

BERLIN = ZoneInfo("Europe/Berlin")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")


@pytest.fixture(autouse=True)
async def wednesday(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Start on a Wednesday at noon."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(datetime(2026, 3, 4, 12, tzinfo=BERLIN))


def _day(text: str, *menus: Any) -> dict[str, Any]:
    return entry(
        datetime.fromisoformat(text).replace(tzinfo=BERLIN).isoformat(), *menus
    )


async def _set_up(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, key: str, person: str = "4711") -> State:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{PROJECT}_{person}_{key}"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def _move_to(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, moment: datetime
) -> None:
    freezer.move_to(moment)
    async_fire_time_changed(hass, moment)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _refresh(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, times: int = 1
) -> None:
    for _ in range(times):
        await _move_to(
            hass,
            freezer,
            datetime.now(BERLIN) + UPDATE_INTERVAL + timedelta(seconds=1),
        )


async def test_states(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test all states and attributes, and the queried range."""
    integration.plan = [
        _day("2026-03-02", menu("Nudeln", ordered=1, issued=1, position=1), menu()),
        _day("2026-03-03", menu()),
        {**_day("2026-03-04"), "menues": None},
        _day(
            "2026-03-05",
            menu("Suppe", ordered=1),
            menu(None, ordered=1, position=2, name="Menü 2"),
        ),
    ]
    integration.overview = {
        10: [
            {
                "date": "2026-03-02T00:00:00+01:00",
                "bestellungen": [
                    {"tblMenueId": 1, "ausgabedatum": "2026-03-02T12:34:00+01:00"}
                ],
            }
        ]
    }
    await _set_up(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    def shown(key: str) -> tuple[str, dict[str, Any]]:
        state = _state(hass, key)
        names = ("date", "dish", "menu", "picked_up", "picked_up_at")
        return state.state, {
            name: state.attributes[name] for name in names if name in state.attributes
        }

    assert shown("monday") == (
        "ordered",
        {
            "date": "2026-03-02",
            "dish": "Nudeln",
            "menu": "Menü 1",
            "picked_up": True,
            "picked_up_at": "2026-03-02T12:34:00+01:00",
        },
    )
    assert shown("tuesday") == ("not_ordered", {"date": "2026-03-03"})
    assert shown("wednesday") == ("no_offer", {"date": "2026-03-04"})
    assert shown("thursday") == (
        "ordered",
        {
            "date": "2026-03-05",
            "dish": "Suppe",
            "menu": "Menü 1 / Menü 2",
            "picked_up": False,
            "picked_up_at": None,
        },
    )
    assert shown("friday") == (STATE_UNKNOWN, {"date": "2026-03-06"})
    assert shown("today") == shown("wednesday")
    assert shown("tomorrow") == shown("thursday")

    variables = integration.query_requests[0]["variables"]
    assert variables["von"][:10] == "2026-03-02"
    assert variables["bis"][:10] == "2026-03-15"
    assert len(integration.query_requests) == 2


async def test_device(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test one device with seven sensors and a calendar."""
    await _set_up(hass, config_entry)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, f"{PROJECT}_4711"), config_entry.entry_id
    )
    assert device is not None
    assert device.name == USERNAME
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    entities = er.async_entries_for_device(er.async_get(hass), device.id)
    assert {entity.unique_id for entity in entities} == {
        f"{PROJECT}_4711_{key}" for key in (*WEEKDAYS, "today", "tomorrow", "meals")
    }


@pytest.mark.parametrize(
    "overview",
    [
        respond(text="<html></html>"),
        respond({"data": {"bestelluebersicht": None}}),
        respond({"errors": [{"message": PORTAL_MESSAGE}]}, status=500),
    ],
)
async def test_no_pickup_times(
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    overview: Handler,
) -> None:
    """Test that the plan is shown even if the pickup times fail."""
    working_handler = integration.query_handler

    async def answer(request: Any) -> Any:
        if "bestelluebersicht" in integration.query_requests[-1]["query"]:
            return await overview(request)
        return await working_handler(request)

    integration.query_handler = answer
    integration.plan = [_day("2026-03-04", menu(ordered=1, issued=1))]
    await _set_up(hass, config_entry)
    state = _state(hass, "today")
    assert state.state == "ordered"
    assert state.attributes["picked_up"] is True
    assert state.attributes["picked_up_at"] is None
    assert len(integration.login_requests) == 1


async def test_session_expires_before_pickup_times(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test that the pickup times never cause another login."""
    working_handler = integration.query_handler

    async def answer(request: Any) -> Any:
        if "bestelluebersicht" in integration.query_requests[-1]["query"]:
            integration.expire_session()
        return await working_handler(request)

    integration.query_handler = answer
    integration.plan = [_day("2026-03-04", menu(ordered=1, issued=1))]
    await _set_up(hass, config_entry)
    assert _state(hass, "today").state == "ordered"
    assert len(integration.login_requests) == 1


async def test_password_changes_before_pickup_times(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test that a rejected login is not mistaken for missing pickup times."""
    integration.plan = [_day("2026-03-04", menu(ordered=1, issued=1))]
    await _set_up(hass, config_entry)
    client = config_entry.runtime_data._client
    working_plan = client.async_get_plan

    async def get_plan(*args: Any) -> Any:
        plan = await working_plan(*args)
        client._token = None
        integration.login_handler = respond({"status": 3, "text": ""})
        return plan

    with patch.object(client, "async_get_plan", get_plan):
        await config_entry.runtime_data.async_refresh()
    assert _state(hass, "today").state == STATE_UNAVAILABLE
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH


@pytest.mark.parametrize(
    ("handler", "offline", "state"),
    [
        (None, True, ConfigEntryState.SETUP_RETRY),
        (respond(text="<html></html>"), False, ConfigEntryState.SETUP_RETRY),
        (respond({"status": 3, "text": ""}), False, ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_setup_fails(  # noqa: PLR0913, PLR0917
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    handler: Handler | None,
    offline: bool,
    state: ConfigEntryState,
) -> None:
    """Test that Home Assistant tries again or asks for new credentials."""
    if handler:
        integration.login_handler = handler
    if offline:
        await integration.server.close()
    await _set_up(hass, config_entry)
    assert config_entry.state is state
    sources = [
        flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()
    ]
    assert sources == ([SOURCE_REAUTH] if state is ConfigEntryState.SETUP_ERROR else [])


async def test_unload(
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that nothing runs after the entry is unloaded."""
    await _set_up(hass, config_entry)
    client = config_entry.runtime_data._client
    assert not client._session.closed
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert client._session.closed

    requests = len(integration.query_requests)
    await _move_to(hass, freezer, datetime(2026, 3, 5, 0, 0, 0, tzinfo=BERLIN))
    await _refresh(hass, freezer)
    assert len(integration.query_requests) == requests
    assert _state(hass, "today").state == STATE_UNAVAILABLE


@pytest.mark.parametrize(
    ("before", "after", "today", "monday"),
    [
        # A weekday changes only today and tomorrow.
        ((2026, 3, 4), (2026, 3, 5), "2026-03-05", "2026-03-02"),
        # From Saturday on, the weekdays show the next week.
        ((2026, 3, 6), (2026, 3, 7), "2026-03-07", "2026-03-09"),
        ((2026, 3, 8), (2026, 3, 9), "2026-03-09", "2026-03-09"),
        # The clocks change on these Sundays.
        ((2026, 3, 28), (2026, 3, 29), "2026-03-29", "2026-03-30"),
        ((2026, 3, 29), (2026, 3, 30), "2026-03-30", "2026-03-30"),
        ((2026, 10, 25), (2026, 10, 26), "2026-10-26", "2026-10-26"),
        ((2026, 12, 31), (2027, 1, 1), "2027-01-01", "2026-12-28"),
    ],
)
async def test_midnight(  # noqa: PLR0913, PLR0917
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    before: tuple[int, int, int],
    after: tuple[int, int, int],
    today: str,
    monday: str,
) -> None:
    """Test that the sensors move to the new day without a request."""
    freezer.move_to(datetime(*before, 23, 30, tzinfo=BERLIN))
    integration.plan = [
        _day(today, menu("Heute", ordered=1)),
        *([] if monday == today else [_day(monday, menu("Montag", ordered=1))]),
    ]
    await _set_up(hass, config_entry)
    assert _state(hass, "today").attributes["date"] != today
    requests = len(integration.query_requests)

    await _move_to(hass, freezer, datetime(*after, tzinfo=BERLIN))
    assert len(integration.query_requests) == requests
    state = _state(hass, "today")
    assert state.state == "ordered"
    assert state.attributes["date"] == today
    assert state.attributes["dish"] == "Heute"
    state = _state(hass, "monday")
    assert state.state == "ordered"
    assert state.attributes["date"] == monday


@pytest.mark.parametrize("offline", [True, False])
async def test_outage(  # noqa: PLR0913, PLR0917
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    offline: bool,
) -> None:
    """Test that no old data is shown, with one log entry for an outage."""
    integration.plan = [
        _day(day, menu(ordered=1)) for day in ("2026-03-04", "2026-03-05")
    ]
    await _set_up(hass, config_entry)
    assert _state(hass, "today").state == "ordered"

    async def disconnect(request: Any) -> Any:
        request.transport.close()

    working_handler = integration.query_handler
    integration.query_handler = disconnect if offline else respond(text=PORTAL_MESSAGE)
    caplog.clear()
    await _refresh(hass, freezer, times=3)
    assert _state(hass, "today").state == STATE_UNAVAILABLE
    records = [
        record
        for record in caplog.records
        if record.name.startswith("custom_components.mensamax_plan")
        and record.levelno >= logging.INFO
    ]
    assert [record.levelno for record in records] == [
        logging.INFO if offline else logging.ERROR
    ]

    integration.query_handler = working_handler
    await _refresh(hass, freezer)
    assert _state(hass, "today").state == "ordered"
    for value in (PORTAL_MESSAGE, PROJECT, FACILITY, PASSWORD, "token-secret"):
        assert value not in "".join(record.getMessage() for record in records)


async def test_intervals(
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that the next attempt comes sooner after a failure."""
    await _set_up(hass, config_entry)
    working_handler = integration.query_handler

    async def expect_update_after(interval: timedelta) -> None:
        requests = len(integration.query_requests)
        start = datetime.now(BERLIN)
        await _move_to(hass, freezer, start + interval - timedelta(minutes=1))
        assert len(integration.query_requests) == requests
        await _move_to(hass, freezer, start + interval + timedelta(seconds=2))
        assert len(integration.query_requests) == requests + 1

    integration.query_handler = respond(text="<html></html>")
    await expect_update_after(UPDATE_INTERVAL)
    await expect_update_after(RETRY_INTERVAL)
    integration.query_handler = working_handler
    await expect_update_after(RETRY_INTERVAL)
    assert _state(hass, "today").state == STATE_UNKNOWN
    await expect_update_after(UPDATE_INTERVAL)


async def test_password_changed(
    hass: HomeAssistant,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a rejected login stops the updates and asks the user."""
    await _set_up(hass, config_entry)
    integration.expire_session()
    working_handler = integration.login_handler
    integration.login_handler = respond({"status": 3, "text": ""})
    await _refresh(hass, freezer, times=3)
    assert _state(hass, "today").state == STATE_UNAVAILABLE
    assert len(integration.login_requests) == 2

    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    integration.login_handler = working_handler
    await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {"username": USERNAME, "password": PASSWORD},
    )
    await hass.async_block_till_done()
    assert _state(hass, "today").state == STATE_UNKNOWN


async def test_two_accounts(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test that a problem of one account does not affect the other."""
    integration.plan = [_day("2026-03-04", menu(ordered=1))]
    await _set_up(hass, config_entry)
    other = MockConfigEntry(
        domain=DOMAIN,
        title="other",
        unique_id=f"{PROJECT}_4712",
        data={**ENTRY_DATA, CONF_PASSWORD: "wrong"},
    )
    await _set_up(hass, other)
    assert other.state is ConfigEntryState.SETUP_ERROR
    assert config_entry.state is ConfigEntryState.LOADED

    await config_entry.runtime_data.async_refresh()
    assert _state(hass, "today").state == "ordered"
    assert len(integration.login_requests) == 2

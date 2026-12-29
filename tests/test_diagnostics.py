"""Test the diagnostics."""

import json

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion

from .portal import (
    FACILITY,
    PASSWORD,
    PROJECT,
    USERNAME,
    FakePortal,
    entry,
    menu,
    respond,
)


@pytest.mark.freeze_time("2026-03-04 12:00:00")
async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    integration: FakePortal,
    config_entry: MockConfigEntry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test that the diagnostics contain no personal data."""
    integration.plan = [
        entry("2026-03-04T00:00:00+01:00", menu("Geheimgericht", ordered=1, issued=1)),
        entry("2026-03-05T00:00:00+01:00", menu("Geheimgericht")),
    ]
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    integration.query_handler = respond(text="Geheimgericht")
    await config_entry.runtime_data.async_refresh()

    result = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)
    assert result == snapshot
    text = json.dumps(result)
    private = (PROJECT, FACILITY, USERNAME, PASSWORD, "4711", "Geheim", "token-secret")
    for value in private:
        assert value not in text


async def test_diagnostics_after_failed_setup(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    integration: FakePortal,
    config_entry: MockConfigEntry,
) -> None:
    """Test that the diagnostics work without any data."""
    integration.login_handler = respond({"status": 3, "text": ""})
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    result = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)
    assert list(result) == ["entry"]
    assert PASSWORD not in json.dumps(result)

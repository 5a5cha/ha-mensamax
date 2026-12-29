"""Test the config flow."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from pytest_homeassistant.common import MockConfigEntry

from custom_components.mensamax_plan.const import CONF_PROJECT, DOMAIN

from .conftest import ENTRY_DATA
from .portal import (
    HOST,
    PASSWORD,
    PORTAL_MESSAGE,
    PROJECT,
    USERNAME,
    FakePortal,
    Handler,
    respond,
)

CREDENTIALS = {CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD}
OUTDATED = {**ENTRY_DATA, CONF_PASSWORD: "outdated"}

FAILURES = [
    (respond({"status": 3, "text": PORTAL_MESSAGE}), "invalid_auth"),
    (respond(text="<html></html>"), "invalid_response"),
    (respond(status=500), "invalid_response"),
    (respond(text="", status=307, Location="https://[broken"), "invalid_response"),
]


@pytest.fixture(autouse=True)
def sessions() -> Iterator[list[aiohttp.ClientSession]]:
    """Check that the flow leaves no session behind."""
    created: list[aiohttp.ClientSession] = []

    def create(*args: Any, **kwargs: Any) -> aiohttp.ClientSession:
        assert kwargs["auto_cleanup"] is False
        created.append(async_create_clientsession(*args, **kwargs))
        return created[-1]

    with patch(
        "custom_components.mensamax_plan.config_flow.async_create_clientsession",
        create,
    ):
        yield created
    assert all(session.closed for session in created)


@pytest.fixture(autouse=True)
def skip_setup() -> Iterator[None]:
    """Do not set up the entries, that has its own tests."""
    with patch("custom_components.mensamax_plan.async_setup_entry"):
        yield


async def _start(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}
    return result


async def _enter(
    hass: HomeAssistant, result: ConfigFlowResult, data: dict[str, Any]
) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


def _suggested(result: ConfigFlowResult) -> dict[str, Any]:
    schema = result["data_schema"]
    assert schema is not None
    return {
        str(key.schema): (key.description or {}).get("suggested_value")
        for key in schema.schema
    }


async def test_user(hass: HomeAssistant, integration: FakePortal) -> None:
    """Test the setup of an account, with spaces around the values."""
    data = {**ENTRY_DATA, CONF_HOST: f" {HOST} ", CONF_PROJECT: f"{PROJECT} "}
    result = await _enter(hass, await _start(hass), data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == USERNAME
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == f"{PROJECT}_4711"
    assert len(integration.login_requests) == 1


async def test_password_is_not_changed(
    hass: HomeAssistant, integration: FakePortal
) -> None:
    """Test that spaces in the password reach the portal."""
    data = {**ENTRY_DATA, CONF_PASSWORD: f" {PASSWORD} "}
    result = await _enter(hass, await _start(hass), data)
    assert result["errors"] == {"base": "invalid_auth"}
    assert integration.login_requests[0]["passwort"] == f" {PASSWORD} "


@pytest.mark.parametrize(("handler", "error"), FAILURES)
async def test_user_error_and_recovery(
    hass: HomeAssistant, integration: FakePortal, handler: Handler, error: str
) -> None:
    """Test a failed login, and that the next one works."""
    working_handler = integration.login_handler
    integration.login_handler = handler
    result = await _enter(hass, await _start(hass), ENTRY_DATA)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert _suggested(result) == {**ENTRY_DATA, CONF_PASSWORD: None}

    integration.login_handler = working_handler
    result = await _enter(hass, result, ENTRY_DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_cannot_connect(
    hass: HomeAssistant, integration: FakePortal
) -> None:
    """Test a portal that is offline."""
    result = await _start(hass)
    await integration.server.close()
    result = await _enter(hass, result, ENTRY_DATA)
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.parametrize("host", [f"https://{HOST}", f"{HOST}/path", "192.0.2.1", ""])
async def test_user_invalid_host(
    hass: HomeAssistant, integration: FakePortal, host: str
) -> None:
    """Test that nothing is sent to an unclear address."""
    result = await _enter(hass, await _start(hass), {**ENTRY_DATA, CONF_HOST: host})
    assert result["errors"] == {CONF_HOST: "invalid_host"}
    assert not integration.login_requests

    result = await _enter(hass, result, ENTRY_DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_already_configured(
    hass: HomeAssistant, integration: FakePortal, config_entry: MockConfigEntry
) -> None:
    """Test that an account cannot be added twice."""
    config_entry.add_to_hass(hass)
    result = await _enter(hass, await _start(hass), ENTRY_DATA)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_same_person_id_in_two_projects(
    hass: HomeAssistant, integration: FakePortal
) -> None:
    """Test that a person ID is unique only within its project."""
    MockConfigEntry(domain=DOMAIN, unique_id="other_4711", data=ENTRY_DATA).add_to_hass(
        hass
    )
    result = await _enter(hass, await _start(hass), ENTRY_DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def _start_change(
    hass: HomeAssistant, entry: MockConfigEntry, step_id: str
) -> ConfigFlowResult:
    """Start a reauthentication or reconfiguration."""
    if step_id == "reauth_confirm":
        result = await entry.start_reauth_flow(hass)
    else:
        result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step_id
    return result


CHANGES = [
    ("reauth_confirm", CREDENTIALS, "reauth_successful"),
    ("reconfigure", ENTRY_DATA, "reconfigure_successful"),
]


@pytest.mark.parametrize(("step_id", "data", "reason"), CHANGES)
@pytest.mark.parametrize(("handler", "error"), FAILURES)
async def test_change(  # noqa: PLR0913, PLR0917
    hass: HomeAssistant,
    integration: FakePortal,
    step_id: str,
    data: dict[str, Any],
    reason: str,
    handler: Handler,
    error: str,
) -> None:
    """Test new credentials, first with an error."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=f"{PROJECT}_4711", data=OUTDATED)
    entry.add_to_hass(hass)
    result = await _start_change(hass, entry, step_id)
    assert _suggested(result) == {
        key: None if key == CONF_PASSWORD else ENTRY_DATA[key] for key in data
    }

    working_handler = integration.login_handler
    integration.login_handler = handler
    result = await _enter(hass, result, data)
    assert result["errors"] == {"base": error}
    assert entry.data == OUTDATED

    integration.login_handler = working_handler
    result = await _enter(hass, result, data)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert entry.data == ENTRY_DATA


@pytest.mark.parametrize(("step_id", "data", "reason"), CHANGES)
async def test_change_to_other_account(
    hass: HomeAssistant,
    integration: FakePortal,
    step_id: str,
    data: dict[str, Any],
    reason: str,
) -> None:
    """Test that an entry keeps its account."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=f"{PROJECT}_4712", data=OUTDATED)
    entry.add_to_hass(hass)
    result = await _enter(hass, await _start_change(hass, entry, step_id), data)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert entry.data == OUTDATED

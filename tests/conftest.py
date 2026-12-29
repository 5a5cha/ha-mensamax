"""Fixtures for the tests."""

import ssl
from collections.abc import AsyncGenerator, Callable
from unittest.mock import patch

import aiohttp
import pytest
import trustme
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.mensamax_plan.api import MensaMaxClient, create_cookie_jar
from custom_components.mensamax_plan.const import (
    CONF_FACILITY,
    CONF_PROJECT,
    DOMAIN,
)

from .portal import (
    FACILITY,
    HOST,
    PASSWORD,
    PROJECT,
    USERNAME,
    FakePortal,
    PortalResolver,
    server_context,
)

type SessionFactory = Callable[[], aiohttp.ClientSession]

ENTRY_DATA = {
    CONF_HOST: HOST,
    CONF_PROJECT: PROJECT,
    CONF_FACILITY: FACILITY,
    CONF_USERNAME: USERNAME,
    CONF_PASSWORD: PASSWORD,
}


@pytest.fixture(scope="session")
def certificate_authority() -> trustme.CA:
    """Return the authority that signs the certificate of the portal."""
    return trustme.CA()


@pytest.fixture
async def portal(
    socket_enabled: None, certificate_authority: trustme.CA
) -> AsyncGenerator[FakePortal]:
    """Run a fake portal. Connections to other addresses stay blocked."""
    fake = FakePortal()
    await fake.server.start_server(
        ssl=server_context(certificate_authority.issue_cert(HOST))
    )
    yield fake
    await fake.server.close()


@pytest.fixture
async def create_session(
    portal: FakePortal, certificate_authority: trustme.CA
) -> AsyncGenerator[SessionFactory]:
    """Return a factory for sessions that reach only the fake portal."""
    sessions: list[aiohttp.ClientSession] = []
    context = ssl.create_default_context()
    certificate_authority.configure_trust(context)

    def create() -> aiohttp.ClientSession:
        assert portal.server.port is not None
        session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                resolver=PortalResolver(portal.server.port), ssl=context
            ),
            cookie_jar=create_cookie_jar(),
        )
        sessions.append(session)
        return session

    yield create
    for session in sessions:
        await session.close()


@pytest.fixture
async def client(create_session: SessionFactory) -> MensaMaxClient:
    """Return a client with valid credentials."""
    return MensaMaxClient(create_session(), HOST, PROJECT, FACILITY, USERNAME, PASSWORD)


@pytest.fixture
async def integration(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    portal: FakePortal,
    certificate_authority: trustme.CA,
) -> AsyncGenerator[FakePortal]:
    """Let the sessions of Home Assistant reach only the fake portal."""
    context = ssl.create_default_context()
    certificate_authority.configure_trust(context)
    assert portal.server.port is not None
    connector = aiohttp.TCPConnector(
        resolver=PortalResolver(portal.server.port), ssl=context
    )
    with patch(
        "homeassistant.helpers.aiohttp_client._async_get_connector",
        return_value=connector,
    ):
        yield portal
    await connector.close()


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """Return the entry of an account."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=USERNAME,
        unique_id=f"{PROJECT}_4711",
        data=ENTRY_DATA,
    )

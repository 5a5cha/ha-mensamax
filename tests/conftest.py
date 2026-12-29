"""Fixtures for the tests."""

import ssl
from collections.abc import AsyncGenerator, Callable

import aiohttp
import pytest
import trustme

from custom_components.mensamax_plan.api import MensaMaxClient, create_cookie_jar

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

"""Data update coordinator for the MensaMax Plan integration."""

import logging
from datetime import date, timedelta
from typing import override

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
    UpdateFailedUnreachable,
)
from homeassistant.util import dt as dt_util

from .api import (
    DayPlan,
    MensaMaxAuthError,
    MensaMaxClient,
    MensaMaxConnectionError,
    MensaMaxError,
    MensaMaxResponseError,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(hours=2)

type MensaMaxConfigEntry = ConfigEntry[MensaMaxCoordinator]


class MensaMaxCoordinator(DataUpdateCoordinator[dict[date, DayPlan]]):
    """Fetch the plan of this week and the next one."""

    config_entry: MensaMaxConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MensaMaxConfigEntry, client: MensaMaxClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            always_update=False,
        )
        self._client = client

    @override
    async def _async_update_data(self) -> dict[date, DayPlan]:
        """Fetch the plan."""
        today = dt_util.now().date()
        monday = today - timedelta(days=today.weekday())
        try:
            plan = await self._client.async_get_plan(
                monday, monday + timedelta(days=13)
            )
            return await self._async_add_pickup_times(plan)
        except MensaMaxAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except MensaMaxConnectionError as err:
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from err
        except MensaMaxResponseError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="invalid_response"
            ) from err

    async def _async_add_pickup_times(
        self, plan: dict[date, DayPlan]
    ) -> dict[date, DayPlan]:
        """Add the pickup times. The plan is usable without them."""
        try:
            return await self._client.async_add_pickup_times(plan)
        except MensaMaxError as err:
            _LOGGER.debug("No pickup times: %s", err)
            return plan

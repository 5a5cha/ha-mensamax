"""Data update coordinator for the MensaMax integration."""

import asyncio
import logging
import math
import time
from datetime import date, timedelta
from typing import override

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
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
    MensaMaxResponseError,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(hours=6)
RETRY_INTERVAL = timedelta(hours=2)  # after a failure

# Longer queries are not tested with a real portal.
_QUERY_DAYS = 14
_MAX_RANGE_DAYS = 366

# Minutes until the calendar may ask again after 1, 2, 3 or more failures in a
# row. Each attempt can cause a login. Regular updates are rare and never wait.
_CALENDAR_PAUSES = (0, 1, 5, 15)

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
        self._calendar_lock = asyncio.Lock()
        self._calendar_failures = 0
        self._calendar_paused_until = 0.0  # on the monotonic clock

    @override
    async def _async_update_data(self) -> dict[date, DayPlan]:
        """Fetch the plan."""
        today = dt_util.now().date()
        monday = today - timedelta(days=today.weekday())
        self.update_interval = RETRY_INTERVAL
        plan = await self._async_fetch(monday, monday + timedelta(days=13))
        self.update_interval = UPDATE_INTERVAL
        self._end_calendar_pause()
        return plan

    async def async_get_range(self, start: date, end: date) -> dict[date, DayPlan]:
        """Return the plan from start to end, both included.

        The portal is asked only if the current data does not cover the range.
        """
        count = (end - start).days + 1
        if count > _MAX_RANGE_DAYS:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="range_too_long",
                translation_placeholders={"days": str(_MAX_RANGE_DAYS)},
            )
        days = [start + timedelta(days=index) for index in range(count)]
        # After a failed update, the data is outdated.
        if self.last_update_success and all(day in self.data for day in days):
            return {day: self.data[day] for day in days}
        # One at a time, so that waiting requests notice a failure.
        async with self._calendar_lock:
            self._check_calendar_pause()
            try:
                plan = await self._async_fetch(start, end)
            except ConfigEntryAuthFailed:
                # Fails the same way, without another login. This makes the
                # entities unavailable, stops the updates and asks for new
                # credentials.
                await self.async_refresh()
                raise
            except UpdateFailed:
                index = min(self._calendar_failures, len(_CALENDAR_PAUSES) - 1)
                self._calendar_failures += 1
                self._calendar_paused_until = (
                    time.monotonic() + _CALENDAR_PAUSES[index] * 60
                )
                raise
            self._end_calendar_pause()
            return plan

    def _check_calendar_pause(self) -> None:
        """Raise an error if the calendar must not ask the portal yet."""
        seconds = self._calendar_paused_until - time.monotonic()
        if seconds > 0:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="calendar_paused",
                translation_placeholders={"minutes": str(math.ceil(seconds / 60))},
            )

    def _end_calendar_pause(self) -> None:
        """Let the calendar ask again, because the portal works."""
        self._calendar_failures = 0
        self._calendar_paused_until = 0.0

    async def _async_fetch(self, start: date, end: date) -> dict[date, DayPlan]:
        """Fetch the plan from start to end, both included."""
        plan: dict[date, DayPlan] = {}
        last = (end - start).days
        try:
            for offset in range(0, last + 1, _QUERY_DAYS):
                plan |= await self._client.async_get_plan(
                    start + timedelta(days=offset),
                    start + timedelta(days=min(offset + _QUERY_DAYS - 1, last)),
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
        except (MensaMaxConnectionError, MensaMaxResponseError) as err:
            _LOGGER.debug("No pickup times: %s", err)
            return plan

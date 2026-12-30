"""The MensaMax Plan integration."""

from datetime import datetime

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_time_change

from .api import MensaMaxClient, create_cookie_jar
from .const import CONF_FACILITY, CONF_PROJECT
from .coordinator import MensaMaxConfigEntry, MensaMaxCoordinator

PLATFORMS = [Platform.CALENDAR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: MensaMaxConfigEntry) -> None:
    """Set up an account from a config entry."""
    # The portal identifies the account by cookies, so no session is shared.
    client = MensaMaxClient(
        async_create_clientsession(hass, cookie_jar=create_cookie_jar()),
        entry.data[CONF_HOST],
        entry.data[CONF_PROJECT],
        entry.data[CONF_FACILITY],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = MensaMaxCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def async_start_day(_now: datetime) -> None:
        """Move the entities to the new day. The data covers it already."""
        coordinator.async_update_listeners()

    entry.async_on_unload(
        async_track_time_change(hass, async_start_day, hour=0, minute=0, second=0)
    )


async def async_unload_entry(hass: HomeAssistant, entry: MensaMaxConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)

"""Diagnostics for the MensaMax Plan integration."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_FACILITY, CONF_PROJECT
from .coordinator import MensaMaxConfigEntry, MensaMaxCoordinator

TO_REDACT = {
    CONF_FACILITY,
    CONF_PASSWORD,
    CONF_PROJECT,
    CONF_USERNAME,
    "title",
    "unique_id",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MensaMaxConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry. Dishes are left out."""
    diagnostics: dict[str, Any] = {
        "entry": async_redact_data(
            {
                "title": entry.title,
                "unique_id": entry.unique_id,
                "data": dict(entry.data),
            },
            TO_REDACT,
        )
    }
    # It is missing if the setup failed.
    coordinator: MensaMaxCoordinator | None = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return diagnostics
    error = coordinator.last_exception
    return diagnostics | {
        "last_update_success": coordinator.last_update_success,
        "last_error": type(error).__name__ if error else None,
        "days": {
            day.isoformat(): {
                "status": plan.status.value,
                "orders": len(plan.meals),
                "picked_up": [meal.picked_up for meal in plan.meals],
                "has_pickup_time": [
                    meal.picked_up_at is not None for meal in plan.meals
                ],
            }
            for day, plan in sorted(coordinator.data.items())
        },
    }

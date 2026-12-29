"""Sensors for the MensaMax Plan integration."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import DayStatus, OrderedMeal
from .coordinator import MensaMaxConfigEntry
from .entity import MensaMaxEntity

# The coordinator fetches everything, the sensors send no requests.
PARALLEL_UPDATES = 0

_SATURDAY = 5
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")


@dataclass(frozen=True, kw_only=True)
class MensaMaxSensorDescription(SensorEntityDescription):
    """Description of a sensor for one day."""

    day_fn: Callable[[date], date]  # from today to the day of the sensor


def _weekday(index: int) -> Callable[[date], date]:
    """Return a function for a day of the week, from Saturday on the next one."""

    def day_fn(today: date) -> date:
        weeks = 1 if today.weekday() >= _SATURDAY else 0
        return today + timedelta(days=index - today.weekday(), weeks=weeks)

    return day_fn


SENSORS = (
    *(
        MensaMaxSensorDescription(key=key, translation_key=key, day_fn=_weekday(index))
        for index, key in enumerate(_WEEKDAYS)
    ),
    MensaMaxSensorDescription(
        key="today", translation_key="today", day_fn=lambda today: today
    ),
    MensaMaxSensorDescription(
        key="tomorrow",
        translation_key="tomorrow",
        day_fn=lambda today: today + timedelta(days=1),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MensaMaxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of an account."""
    async_add_entities(
        MensaMaxSensor(entry.runtime_data, description) for description in SENSORS
    )


class MensaMaxSensor(MensaMaxEntity, SensorEntity):
    """Order status of one day."""

    entity_description: MensaMaxSensorDescription
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [status.value for status in DayStatus]  # noqa: RUF012

    @property
    def _day(self) -> date:
        """Return the day that the sensor shows now."""
        return self.entity_description.day_fn(dt_util.now().date())

    @property
    @override
    def native_value(self) -> str | None:
        """Return the status, or None if the portal says nothing about the day."""
        plan = self.coordinator.data.get(self._day)
        return plan.status.value if plan else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the day and what is ordered."""
        day = self._day
        attributes: dict[str, Any] = {"date": day.isoformat()}
        plan = self.coordinator.data.get(day)
        if plan and plan.status is DayStatus.ORDERED:
            attributes |= _describe_meals(plan.meals)
        return attributes


def _describe_meals(meals: tuple[OrderedMeal, ...]) -> dict[str, Any]:
    """Return the attributes for the ordered meals of a day."""
    pickups = [meal.picked_up for meal in meals]
    times = [meal.picked_up_at for meal in meals if meal.picked_up_at]
    return {
        "dish": " / ".join(meal.dish for meal in meals if meal.dish) or None,
        "menu": " / ".join(meal.menu for meal in meals if meal.menu) or None,
        "picked_up": True if True in pickups else None if None in pickups else False,
        "picked_up_at": min(times).isoformat() if times else None,
    }

"""Calendar for the MensaMax integration."""

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import override

from homeassistant.components.calendar import (
    CalendarEntity,
    CalendarEntityDescription,
    CalendarEvent,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.translation import async_get_cached_translations
from homeassistant.util import dt as dt_util

from .api import DayPlan, OrderedMeal
from .const import DOMAIN
from .coordinator import MensaMaxConfigEntry
from .entity import MensaMaxEntity

# Only the coordinator updates the state.
PARALLEL_UPDATES = 0

CALENDAR = CalendarEntityDescription(key="meals", translation_key="meals")

# Events have no translations of their own, so they use those of a sensor.
_TEXTS = f"component.{DOMAIN}.entity.sensor.today"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MensaMaxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the calendar of an account."""
    async_add_entities([MensaMaxCalendar(entry.runtime_data, CALENDAR)])


class MensaMaxCalendar(MensaMaxEntity, CalendarEntity):
    """Ordered meals, each as an event for the whole day."""

    entity_description: CalendarEntityDescription

    @property
    @override
    def event(self) -> CalendarEvent | None:
        """Return the meal of today or the next one."""
        today = dt_util.now().date()
        plan = {
            day: day_plan
            for day, day_plan in self.coordinator.data.items()
            if day >= today
        }
        return next(iter(self._create_events(plan)), None)

    @override
    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the meals in a time range. The end is not included."""
        # Local times would compare wrongly when the clocks change.
        if start_date.timestamp() >= end_date.timestamp():
            return []
        start = dt_util.as_local(start_date).date()
        end = (dt_util.as_local(end_date) - timedelta(microseconds=1)).date()
        return self._create_events(await self.coordinator.async_get_range(start, end))

    def _create_events(self, plan: Mapping[date, DayPlan]) -> list[CalendarEvent]:
        """Return the events for all ordered meals, sorted by day."""
        texts = async_get_cached_translations(
            self.hass, self.hass.config.language, "entity", DOMAIN
        )
        today = dt_util.now().date()
        return [
            CalendarEvent(
                start=day,
                end=day + timedelta(days=1),
                summary=meal.dish or meal.menu or _text(texts, "state.ordered"),
                description=_describe(meal, texts, is_past=day < today),
            )
            for day, day_plan in sorted(plan.items())
            for meal in day_plan.meals
        ]


def _text(texts: Mapping[str, str], key: str) -> str:
    """Return a text. It can be missing while the language is being changed."""
    return texts.get(f"{_TEXTS}.{key}", key)


def _describe(
    meal: OrderedMeal, texts: Mapping[str, str], *, is_past: bool
) -> str | None:
    """Return the menu and the pickup of a meal."""
    lines = [meal.menu] if meal.menu else []
    if meal.picked_up_at:
        label = _text(texts, "state_attributes.picked_up_at.name")
        lines.append(f"{label}: {meal.picked_up_at:%H:%M}")
    elif meal.picked_up or (is_past and meal.picked_up is False):
        # Until the day is over, a missing pickup means nothing.
        label = _text(texts, "state_attributes.picked_up.name")
        answer = "true" if meal.picked_up else "false"
        value = _text(texts, f"state_attributes.picked_up.state.{answer}")
        lines.append(f"{label}: {value}")
    return "\n".join(lines) or None

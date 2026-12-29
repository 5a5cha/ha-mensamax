"""Base entity for the MensaMax Plan integration."""

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MensaMaxCoordinator


class MensaMaxEntity(CoordinatorEntity[MensaMaxCoordinator]):
    """Entity of an account."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: MensaMaxCoordinator, description: EntityDescription
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self.entity_description = description
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, str(entry.unique_id))},
            name=entry.title,
            manufacturer="MensaMax",
            configuration_url=f"https://{entry.data[CONF_HOST]}",
        )

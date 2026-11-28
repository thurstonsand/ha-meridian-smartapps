"""Base entity shared by every Meridian SmartApps sensor."""

from typing import TYPE_CHECKING

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_ACCOUNT_SLUG, DOMAIN
from .coordinator import MeridianCoordinator

MANUFACTURER = "Meridian Cooperative"


class MeridianEntity(CoordinatorEntity[MeridianCoordinator]):
    """One entity belonging to the tracked utility service account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MeridianCoordinator, key: str) -> None:
        """Place the entity on this entry's service device."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        if TYPE_CHECKING:
            assert entry is not None
        slug: str = entry.data[CONF_ACCOUNT_SLUG]
        account = coordinator.data.account
        self._attr_unique_id = f"{slug}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, slug)},
            entry_type=DeviceEntryType.SERVICE,
            name=entry.title,
            manufacturer=MANUFACTURER,
            model=account.service_type or "Utility Service",
            serial_number=account.meter or None,
            configuration_url=f"https://{entry.data[CONF_HOST]}/onlineportal/",
        )

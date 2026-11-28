"""The Meridian SmartApps integration."""

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, CONF_HOST, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import ATTR_CLEAR_CACHE, DOMAIN, SERVICE_RECONCILE
from .coordinator import MeridianCoordinator
from .meridian import MeridianClient
from .store import BillStore, async_remove_bills

type MeridianConfigEntry = ConfigEntry[MeridianCoordinator]

PLATFORMS: list[Platform] = [Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    DOMAIN
)

RECONCILE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_CLEAR_CACHE, default=False): cv.boolean,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration actions."""
    hass.services.async_register(
        DOMAIN, SERVICE_RECONCILE, _async_reconcile, schema=RECONCILE_SCHEMA
    )
    return True


async def _async_reconcile(call: ServiceCall) -> None:
    """Refresh billing data and re-import Energy statistics immediately."""
    entry_id: str = call.data[ATTR_CONFIG_ENTRY_ID]
    entry = call.hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_entry",
            translation_placeholders={"entry_id": entry_id},
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
            translation_placeholders={"target": entry.title},
        )

    coordinator: MeridianCoordinator = entry.runtime_data
    if call.data[ATTR_CLEAR_CACHE]:
        coordinator.request_refetch()
    await coordinator.async_refresh()
    if not coordinator.last_update_success:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="reconcile_failed",
            translation_placeholders={"error": str(coordinator.last_exception)},
        )


async def async_setup_entry(hass: HomeAssistant, entry: MeridianConfigEntry) -> bool:
    """Set up one Meridian SmartApps service account."""
    local_zone = dt_util.get_default_time_zone()
    client = MeridianClient(async_get_clientsession(hass), entry.data[CONF_HOST])
    store = BillStore(hass, entry_id=entry.entry_id)
    await store.async_load()
    coordinator = MeridianCoordinator(hass, entry, client, local_zone, store)
    await coordinator.async_config_entry_first_refresh()

    entry.async_on_unload(coordinator.async_add_listener(lambda: None))
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MeridianConfigEntry) -> bool:
    """Unload one Meridian SmartApps config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: MeridianConfigEntry) -> None:
    """Remove cached bill records when the entry is deleted."""
    await async_remove_bills(hass, entry.entry_id)

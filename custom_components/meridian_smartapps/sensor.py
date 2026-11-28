"""Sensors exposed for one Meridian SmartApps service account."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MeridianConfigEntry
from .const import CURRENCY_UNIT
from .coordinator import MeridianCoordinator, MeridianData
from .entity import MeridianEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class MeridianSensorEntityDescription(SensorEntityDescription):
    """Describes one sensor and how to read it from coordinator data."""

    value_fn: Callable[[MeridianData], float | int | date | datetime | None]
    attributes_fn: Callable[[MeridianData], dict[str, Any]] | None = None


def _usage_attributes(data: MeridianData) -> dict[str, Any]:
    bill = data.latest_bill
    if bill is None:
        return {}
    return {
        "begin_read": bill.begin_read,
        "end_read": bill.end_read,
        "therms_used": bill.therms_used,
        "therm_factor": bill.therm_factor,
        "service_from": bill.service_from.isoformat(),
        "service_to": bill.service_to.isoformat(),
        "days_of_service": bill.days_of_service,
        "statement_date": bill.statement_date.isoformat(),
        "bill_type": bill.bill_type,
    }


def _cost_attributes(data: MeridianData) -> dict[str, Any]:
    bill = data.latest_bill
    if bill is None:
        return {}
    return {
        "gas_charges": bill.gas_charges,
        "agl_base_charge": bill.agl_base_charge,
        "customer_service_charge": bill.customer_service_charge,
        "other_charges": bill.other_charges,
        "sales_tax": bill.sales_tax,
        "price_per_therm": bill.price_per_therm,
        "rate_plan": bill.rate_plan,
        "rate_plan_expiration": (
            None
            if bill.rate_plan_expiration is None
            else bill.rate_plan_expiration.isoformat()
        ),
        "dddc_factor": bill.dddc_factor,
        "due_date": None if bill.due_date is None else bill.due_date.isoformat(),
    }


def _balance_attributes(data: MeridianData) -> dict[str, Any]:
    account = data.account
    return {
        "due_date": None if account.due_date is None else account.due_date.isoformat(),
        "status": account.status,
        "pending_meter_read_date": (
            None
            if data.pending_meter_read_date is None
            else data.pending_meter_read_date.isoformat()
        ),
    }


SENSORS: tuple[MeridianSensorEntityDescription, ...] = (
    MeridianSensorEntityDescription(
        key="latest_bill_usage",
        translation_key="latest_bill_usage",
        device_class=SensorDeviceClass.GAS,
        native_unit_of_measurement=UnitOfVolume.CENTUM_CUBIC_FEET,
        suggested_unit_of_measurement=UnitOfVolume.CENTUM_CUBIC_FEET,
        suggested_display_precision=0,
        value_fn=lambda data: (
            None if data.latest_bill is None else data.latest_bill.ccf_used
        ),
        attributes_fn=_usage_attributes,
    ),
    MeridianSensorEntityDescription(
        key="latest_bill_cost",
        translation_key="latest_bill_cost",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_UNIT,
        suggested_display_precision=2,
        value_fn=lambda data: (
            None if data.latest_bill is None else data.latest_bill.total_charges
        ),
        attributes_fn=_cost_attributes,
    ),
    MeridianSensorEntityDescription(
        key="current_balance",
        translation_key="current_balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_UNIT,
        suggested_display_precision=2,
        value_fn=lambda data: data.account.balance,
        attributes_fn=_balance_attributes,
    ),
    MeridianSensorEntityDescription(
        key="latest_meter_reading",
        translation_key="latest_meter_reading",
        device_class=SensorDeviceClass.GAS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfVolume.CENTUM_CUBIC_FEET,
        suggested_unit_of_measurement=UnitOfVolume.CENTUM_CUBIC_FEET,
        suggested_display_precision=0,
        value_fn=lambda data: (
            None if data.latest_bill is None else data.latest_bill.end_read
        ),
    ),
    MeridianSensorEntityDescription(
        key="last_poll",
        translation_key="last_poll",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.last_poll,
    ),
    MeridianSensorEntityDescription(
        key="latest_bill_date",
        translation_key="latest_bill_date",
        device_class=SensorDeviceClass.DATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: (
            None if data.latest_bill is None else data.latest_bill.statement_date
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeridianConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors for one Meridian SmartApps config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        MeridianSensor(coordinator, description) for description in SENSORS
    )


class MeridianSensor(SensorEntity, MeridianEntity):  # pyright: ignore[reportIncompatibleVariableOverride]
    """One sensor on a Meridian SmartApps service device."""

    entity_description: MeridianSensorEntityDescription  # pyright: ignore[reportIncompatibleVariableOverride]

    def __init__(
        self,
        coordinator: MeridianCoordinator,
        description: MeridianSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description  # pyright: ignore[reportIncompatibleVariableOverride]

    @property
    def native_value(self) -> float | int | date | datetime | None:  # pyright: ignore[reportIncompatibleVariableOverride]
        """Return the current sensor value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:  # pyright: ignore[reportIncompatibleVariableOverride]
        """Return optional attributes for this sensor."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)

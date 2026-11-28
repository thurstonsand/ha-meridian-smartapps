"""Redacted diagnostics dump for a Meridian SmartApps config entry."""

from collections.abc import Mapping, Sequence
from typing import Any

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.redact import async_redact_data  # pyright: ignore[reportUnknownVariableType]

from . import MeridianConfigEntry
from .const import CONF_ACCOUNT, CONF_ACCOUNT_SLUG

TO_REDACT = {CONF_PASSWORD, CONF_USERNAME}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MeridianConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for one Meridian SmartApps config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    identifiers: list[tuple[str, str]] = [
        ("account", entry.data[CONF_ACCOUNT]),
        ("account_slug", entry.data[CONF_ACCOUNT_SLUG]),
    ]
    if data.account.member_number:
        identifiers.append(("member", data.account.member_number))
    seen_meters: set[str] = set()
    if data.account.meter:
        seen_meters.add(data.account.meter)
    seen_agl: set[str] = set()
    for bill in data.parsed_bills:
        if bill.meter_number:
            seen_meters.add(bill.meter_number)
        if bill.agl_number:
            seen_agl.add(bill.agl_number)
    identifiers.extend(("meter", meter) for meter in sorted(seen_meters))
    identifiers.extend(("agl_number", agl) for agl in sorted(seen_agl))

    dump: dict[str, Any] = {
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": async_redact_data(entry.data, TO_REDACT),
            "options": dict(entry.options),
        },
        "statistic_ids": coordinator.statistic_ids,
        "last_update_success": coordinator.last_update_success,
        "last_poll": data.last_poll.isoformat(),
        "account": {
            "service_type": data.account.service_type,
            "status": data.account.status,
            "balance": data.account.balance,
            "due_date": (
                None
                if data.account.due_date is None
                else data.account.due_date.isoformat()
            ),
            "read_date": (
                None
                if data.account.read_date is None
                else data.account.read_date.isoformat()
            ),
        },
        "coop_number": data.bills_response.coop_number,
        "bill_count": len(data.parsed_bills),
        "parsed_bills": [bill.to_dict() for bill in data.parsed_bills],
    }
    return redact_identifiers(dump, identifiers)


def redact_identifiers(payload: Any, identifiers: Sequence[tuple[str, str]]) -> Any:
    """Replace sensitive utility identifiers wherever they appear."""
    if isinstance(payload, str):
        result = payload
        for kind, identifier in identifiers:
            if identifier:
                result = result.replace(identifier, f"**REDACTED_{kind}**")
        return result
    if isinstance(payload, Mapping):
        return {
            (
                redact_identifiers(key, identifiers) if isinstance(key, str) else key
            ): redact_identifiers(value, identifiers)
            for key, value in payload.items()  # pyright: ignore[reportUnknownVariableType]
        }
    if isinstance(payload, list | tuple):
        return [redact_identifiers(one, identifiers) for one in payload]  # pyright: ignore[reportUnknownVariableType]
    return payload

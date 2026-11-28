"""Persistent cache of parsed statement PDFs for one config entry."""

from datetime import date
from typing import Any, cast

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .meridian import ParsedBill

STORAGE_VERSION = 1


def _storage_key(entry_id: str) -> str:
    return f"{DOMAIN}.{entry_id}.bills"


class BillStore:
    """Stores parsed bills keyed by ViewBills billing date so PDFs are fetched once."""

    def __init__(self, hass: HomeAssistant, *, entry_id: str) -> None:
        """Initialize the per-entry bill store."""
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, _storage_key(entry_id)
        )
        self._bills: dict[date, ParsedBill] = {}

    @property
    def bills(self) -> dict[date, ParsedBill]:
        """Return a shallow copy of cached bills keyed by billing date."""
        return dict(self._bills)

    async def async_load(self) -> None:
        """Load cached bills from disk."""
        raw = await self._store.async_load()
        if not isinstance(raw, dict):
            self._bills = {}
            return
        entries = raw.get("bills")
        if not isinstance(entries, dict):
            self._bills = {}
            return
        loaded: dict[date, ParsedBill] = {}
        for key, item in cast("dict[str, Any]", entries).items():
            if isinstance(item, dict):
                bill = ParsedBill.from_dict(cast("dict[str, Any]", item))
                loaded[date.fromisoformat(key)] = bill
        self._bills = loaded

    async def async_put(self, billing_date: date, bill: ParsedBill) -> None:
        """Save or replace one parsed bill under its ViewBills billing date."""
        self._bills[billing_date] = bill
        await self._async_save()

    async def _async_save(self) -> None:
        payload: dict[str, Any] = {
            "bills": {
                day.isoformat(): bill.to_dict()
                for day, bill in sorted(self._bills.items())
            }
        }
        await self._store.async_save(payload)


async def async_remove_bills(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the bill cache file when a config entry is deleted."""
    store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, _storage_key(entry_id))
    await store.async_remove()

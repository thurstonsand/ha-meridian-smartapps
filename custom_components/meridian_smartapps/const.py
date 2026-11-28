"""Constants for the Meridian SmartApps integration."""

from typing import Final

DOMAIN: Final = "meridian_smartapps"

CONF_ACCOUNT: Final = "account"
CONF_ACCOUNT_SLUG: Final = "account_slug"
CONF_POLL_INTERVAL_MINUTES: Final = "poll_interval_minutes"

DEFAULT_HOST: Final = "billing.utility.org"
# Statements post once a month, so twice-daily polling catches new bills
# promptly without hammering the portal.
DEFAULT_POLL_INTERVAL_MINUTES: Final = 720
MINIMUM_POLL_INTERVAL_MINUTES: Final = 60

CURRENCY_UNIT: Final = "USD"

SERVICE_RECONCILE: Final = "reconcile"
ATTR_CLEAR_CACHE: Final = "clear_cache"

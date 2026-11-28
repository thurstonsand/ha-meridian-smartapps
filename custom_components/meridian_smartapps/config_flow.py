"""Config flow for the Meridian SmartApps integration."""

from collections.abc import Mapping
import math
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,  # pyright: ignore[reportUnknownVariableType]
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,  # pyright: ignore[reportUnknownVariableType]
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,  # pyright: ignore[reportUnknownVariableType]
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .const import (
    CONF_ACCOUNT,
    CONF_ACCOUNT_SLUG,
    CONF_POLL_INTERVAL_MINUTES,
    DEFAULT_HOST,
    DEFAULT_POLL_INTERVAL_MINUTES,
    DOMAIN,
    MINIMUM_POLL_INTERVAL_MINUTES,
)
from .meridian import AccountSummary, AuthError, ClientError, MeridianClient


def portal_host(value: str) -> str:
    """Conform a host input to a bare hostname."""
    return (
        value.strip()
        .removeprefix("https://")
        .removeprefix("http://")
        .split("/", maxsplit=1)[0]
        .rstrip("/")
    )


USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST, default=DEFAULT_HOST): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="url")
        ),
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
    }
)

REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
    }
)

CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="username")
        ),
        **REAUTH_SCHEMA.schema,
    }
)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(
            CONF_POLL_INTERVAL_MINUTES, default=DEFAULT_POLL_INTERVAL_MINUTES
        ): NumberSelector(
            NumberSelectorConfig(
                min=MINIMUM_POLL_INTERVAL_MINUTES,
                step=1,
                unit_of_measurement="min",
                mode=NumberSelectorMode.BOX,
            )
        )
    }
)


class MeridianConfigFlow(ConfigFlow, domain=DOMAIN):
    """Walk the user from portal credentials to one tracked utility account."""

    VERSION = 1
    MINOR_VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow for tuning the poll interval."""
        return MeridianOptionsFlow()

    def __init__(self) -> None:
        """Initialize carried flow state."""
        self._credentials: dict[str, str] = {}
        self._accounts: dict[str, AccountSummary] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect portal host and credentials, then discover accounts."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = portal_host(str(user_input[CONF_HOST]))
            username = str(user_input[CONF_USERNAME]).strip()
            password = str(user_input[CONF_PASSWORD])
            accounts, error = await self._async_authenticate(host, username, password)
            if error is not None:
                errors["base"] = error
            else:
                assert accounts is not None
                if not accounts:
                    return self.async_abort(reason="no_accounts")
                self._credentials = {
                    CONF_HOST: host,
                    CONF_USERNAME: username,
                    CONF_PASSWORD: password,
                }
                self._accounts = {acc.account_slug: acc for acc in accounts}
                if len(self._accounts) == 1:
                    only = next(iter(self._accounts.values()))
                    return await self._async_finish_account(only)
                return await self.async_step_account()

        return self.async_show_form(
            step_id="user", data_schema=USER_SCHEMA, errors=errors
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick which service account on the login to configure."""
        if user_input is not None:
            account = self._accounts[str(user_input[CONF_ACCOUNT])]
            return await self._async_finish_account(account)

        options = [
            SelectOptionDict(
                value=acc.account_slug,
                label=_account_label(acc),
            )
            for acc in self._accounts.values()
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_ACCOUNT): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                )
            }
        )
        return self.async_show_form(step_id="account", data_schema=schema)

    async def _async_finish_account(self, account: AccountSummary) -> ConfigFlowResult:
        await self.async_set_unique_id(account.account_slug)
        self._abort_if_unique_id_configured()
        title = _entry_title(account)
        return self.async_create_entry(
            title=title,
            data={
                **self._credentials,
                CONF_ACCOUNT: account.account_id,
                CONF_ACCOUNT_SLUG: account.account_slug,
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication when the portal rejects stored credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Accept a fresh password for the existing username."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            password = str(user_input[CONF_PASSWORD])
            _, error = await self._async_authenticate(
                entry.data[CONF_HOST], entry.data[CONF_USERNAME], password
            )
            if error is None:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={CONF_PASSWORD: password},
                    reason="reauth_successful",
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={CONF_USERNAME: entry.data[CONF_USERNAME]},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace credentials while verifying they still see the same account."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            username = str(user_input[CONF_USERNAME]).strip()
            password = str(user_input[CONF_PASSWORD])
            accounts, error = await self._async_authenticate(
                entry.data[CONF_HOST], username, password
            )
            if error is not None:
                errors["base"] = error
            else:
                assert accounts is not None
                slugs = {acc.account_slug for acc in accounts}
                if entry.unique_id in slugs:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={CONF_USERNAME: username, CONF_PASSWORD: password},
                    )
                errors["base"] = "wrong_account"

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA,
                user_input or {CONF_USERNAME: entry.data[CONF_USERNAME]},
            ),
            errors=errors,
        )

    async def _async_authenticate(
        self, host: str, username: str, password: str
    ) -> tuple[list[AccountSummary] | None, str | None]:
        """Authenticate against the portal and map errors to config-flow keys."""
        client = self._new_client(host)
        try:
            accounts = await client.authenticate(username, password)
        except AuthError:
            return None, "invalid_auth"
        except ClientError:
            return None, "cannot_connect"
        return accounts, None

    def _new_client(self, host: str) -> MeridianClient:
        return MeridianClient(async_get_clientsession(self.hass), host)


class MeridianOptionsFlow(OptionsFlow):
    """Configure how frequently the coordinator polls Meridian SmartApps."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate poll interval and reload entry."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                interval = poll_interval_from_input(
                    user_input[CONF_POLL_INTERVAL_MINUTES]
                )
            except ValueError:
                errors[CONF_POLL_INTERVAL_MINUTES] = "invalid_poll_interval"
            else:
                options = {CONF_POLL_INTERVAL_MINUTES: interval}
                self.hass.config_entries.async_update_entry(entry, options=options)
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_create_entry(data=options)

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, user_input or entry.options
            ),
            errors=errors,
        )


def poll_interval_from_input(value: Any) -> int:
    """Validate a whole-minute poll interval above the minimum."""
    try:
        minutes = float(value)
    except (TypeError, ValueError) as err:
        raise ValueError("poll interval is not a number") from err
    if (
        not math.isfinite(minutes)
        or not minutes.is_integer()
        or minutes < MINIMUM_POLL_INTERVAL_MINUTES
    ):
        raise ValueError(f"poll interval {value!r} is invalid")
    return int(minutes)


def _account_label(account: AccountSummary) -> str:
    address = account.service_address.title() if account.service_address else ""
    svc = account.service_type or "Utility"
    if address:
        return f"{address} — {svc} ({account.account_id})"
    return f"{svc} ({account.account_id})"


def _entry_title(account: AccountSummary) -> str:
    if account.service_address:
        return account.service_address.title()
    return f"Meridian {account.account_id}"

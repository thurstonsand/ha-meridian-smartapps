"""Tests for Meridian SmartApps config, reauth, reconfigure, and options flows."""

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.meridian_smartapps.config_flow import (
    poll_interval_from_input,
    portal_host,
)
from custom_components.meridian_smartapps.const import (
    CONF_ACCOUNT,
    CONF_ACCOUNT_SLUG,
    CONF_POLL_INTERVAL_MINUTES,
    DOMAIN,
)
from custom_components.meridian_smartapps.meridian import AuthError, ClientError

from .conftest import (
    ACCOUNT_ID,
    ACCOUNT_SLUG,
    HOST,
    PASSWORD,
    USERNAME,
    sample_accounts,
)


@pytest.fixture(autouse=True)
def bypass_setup_entry() -> Generator[AsyncMock]:
    """Skip full integration setup during config flow tests."""
    with patch(
        "custom_components.meridian_smartapps.async_setup_entry",
        return_value=True,
    ) as setup_mock:
        yield setup_mock


def test_portal_host_and_poll_interval_helpers() -> None:
    """Host normalization and poll interval validation reject bad inputs."""
    assert portal_host("https://billing.utility.org/onlineportal/") == HOST
    assert portal_host("http://billing.utility.org/") == HOST
    assert poll_interval_from_input(720.0) == 720
    for bad in ("abc", 30, 60.5, float("inf")):
        with pytest.raises(ValueError):
            poll_interval_from_input(bad)


async def test_user_flow_multi_account_selection(
    hass: HomeAssistant, recorder_mock: object, mock_client: AsyncMock
) -> None:
    """A login with two accounts presents the account picker and creates the entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_HOST: f"https://{HOST}/onlineportal/",
            CONF_USERNAME: f" {USERNAME} ",
            CONF_PASSWORD: PASSWORD,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_ACCOUNT: ACCOUNT_SLUG},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "123 Example Parkway"
    assert result["data"] == {
        CONF_HOST: HOST,
        CONF_USERNAME: USERNAME,
        CONF_PASSWORD: PASSWORD,
        CONF_ACCOUNT: ACCOUNT_ID,
        CONF_ACCOUNT_SLUG: ACCOUNT_SLUG,
    }


async def test_user_flow_single_account_auto_creates(
    hass: HomeAssistant, recorder_mock: object, mock_client: AsyncMock
) -> None:
    """A login with one account skips the picker step."""
    mock_client.authenticate.return_value = [sample_accounts()[1]]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: HOST, CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ACCOUNT_SLUG] == ACCOUNT_SLUG


async def test_user_flow_errors_and_aborts(
    hass: HomeAssistant,
    recorder_mock: object,
    mock_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Auth errors, connection errors, empty accounts, and duplicates behave cleanly."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    mock_client.authenticate.side_effect = AuthError("bad creds")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: HOST, CONF_USERNAME: USERNAME, CONF_PASSWORD: "wrong"},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    mock_client.authenticate.side_effect = ClientError("offline")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: HOST, CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
    )
    assert result["errors"] == {"base": "cannot_connect"}

    mock_client.authenticate.side_effect = None
    mock_client.authenticate.return_value = []
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: HOST, CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_accounts"

    mock_config_entry.add_to_hass(hass)
    mock_client.authenticate.return_value = [sample_accounts()[1]]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: HOST, CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_reconfigure_and_options_flows(
    hass: HomeAssistant,
    recorder_mock: object,
    mock_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Reauth, reconfigure, and options flows update entry data and options."""
    mock_config_entry.add_to_hass(hass)

    # Reauth flow: invalid auth, cannot connect, then success
    reauth = await mock_config_entry.start_reauth_flow(hass)
    assert reauth["type"] is FlowResultType.FORM
    assert reauth["step_id"] == "reauth_confirm"

    mock_client.authenticate.side_effect = AuthError("still bad")
    reauth = await hass.config_entries.flow.async_configure(
        reauth["flow_id"], {CONF_PASSWORD: "still-wrong"}
    )
    assert reauth["errors"] == {"base": "invalid_auth"}

    mock_client.authenticate.side_effect = ClientError("timeout")
    reauth = await hass.config_entries.flow.async_configure(
        reauth["flow_id"], {CONF_PASSWORD: "still-wrong"}
    )
    assert reauth["errors"] == {"base": "cannot_connect"}

    mock_client.authenticate.side_effect = None
    reauth = await hass.config_entries.flow.async_configure(
        reauth["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert reauth["type"] is FlowResultType.ABORT
    assert reauth["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_PASSWORD] == "new-password"

    # Reconfigure flow: auth error, connection error, wrong account, then success
    reconf = await mock_config_entry.start_reconfigure_flow(hass)
    assert reconf["step_id"] == "reconfigure"

    mock_client.authenticate.side_effect = AuthError("bad")
    reconf = await hass.config_entries.flow.async_configure(
        reconf["flow_id"], {CONF_USERNAME: "bad", CONF_PASSWORD: "pw"}
    )
    assert reconf["errors"] == {"base": "invalid_auth"}

    mock_client.authenticate.side_effect = ClientError("down")
    reconf = await hass.config_entries.flow.async_configure(
        reconf["flow_id"], {CONF_USERNAME: "bad", CONF_PASSWORD: "pw"}
    )
    assert reconf["errors"] == {"base": "cannot_connect"}

    mock_client.authenticate.side_effect = None
    mock_client.authenticate.return_value = [sample_accounts()[0]]
    reconf = await hass.config_entries.flow.async_configure(
        reconf["flow_id"], {CONF_USERNAME: "otheruser", CONF_PASSWORD: "pw2"}
    )
    assert reconf["errors"] == {"base": "wrong_account"}

    mock_client.authenticate.return_value = sample_accounts()
    reconf = await hass.config_entries.flow.async_configure(
        reconf["flow_id"], {CONF_USERNAME: "updateduser", CONF_PASSWORD: "pw2"}
    )
    assert reconf["type"] is FlowResultType.ABORT
    assert reconf["reason"] == "reconfigure_successful"
    assert mock_config_entry.data[CONF_USERNAME] == "updateduser"

    # Options flow: invalid interval rejected, then valid interval accepted
    opts = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    opts = await hass.config_entries.options.async_configure(
        opts["flow_id"], {CONF_POLL_INTERVAL_MINUTES: 60.5}
    )
    assert opts["type"] is FlowResultType.FORM
    assert opts["errors"] == {CONF_POLL_INTERVAL_MINUTES: "invalid_poll_interval"}

    opts = await hass.config_entries.options.async_configure(
        opts["flow_id"], {CONF_POLL_INTERVAL_MINUTES: 1440}
    )
    assert opts["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == {CONF_POLL_INTERVAL_MINUTES: 1440}

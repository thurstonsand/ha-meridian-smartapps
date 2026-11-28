"""End-to-end integration tests with Home Assistant recorder and sensors."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.recorder import get_instance
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.meridian_smartapps.const import (
    ATTR_CLEAR_CACHE,
    DOMAIN,
    SERVICE_RECONCILE,
)
from custom_components.meridian_smartapps.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.meridian_smartapps.meridian import (
    AuthError,
    ClientError,
    PdfNotAvailableError,
)
from custom_components.meridian_smartapps.writer import (
    COST_KIND,
    USAGE_KIND,
    StatisticsWriter,
    owned_series,
)

from .conftest import (
    ACCOUNT_ID,
    ACCOUNT_SLUG,
    MEMBER_NUMBER,
    METER_NUMBER,
    NORMAL_BILL_TEXT,
    PASSWORD,
    USERNAME,
    make_text_pdf,
    sample_accounts,
)


async def test_setup_writes_statistics_caches_pdfs_and_exposes_sensors(
    hass: HomeAssistant,
    recorder_mock: object,
    mock_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """First setup parses all 3 PDFs, imports exact Energy stats, and populates sensors."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_client.fetch_bill_pdf.call_count == 3

    # Verify external statistics in the recorder match exact cumulative totals.
    usage_id = f"{DOMAIN}:{ACCOUNT_SLUG}_usage"
    cost_id = f"{DOMAIN}:{ACCOUNT_SLUG}_cost"
    stats = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 8, 1, tzinfo=UTC),
        None,
        {usage_id, cost_id},
        "hour",
        None,
        {"state", "sum"},
    )
    assert len(stats[usage_id]) == 55
    assert stats[usage_id][-1]["sum"] == pytest.approx(40.0, abs=1e-5)
    assert stats[cost_id][-1]["sum"] == pytest.approx(206.69, abs=1e-4)

    # Verify sensors reflect the latest (Nov 3) bill in CCF and live balance.
    usage_state = hass.states.get("sensor.123_example_parkway_latest_bill_usage")
    assert usage_state is not None
    assert usage_state.state == "35"
    assert usage_state.attributes["unit_of_measurement"] == "CCF"
    assert usage_state.attributes["begin_read"] == 1960
    assert usage_state.attributes["end_read"] == 1995
    assert usage_state.attributes["therms_used"] == 36.0
    assert usage_state.attributes["service_from"] == "2026-09-22"

    cost_state = hass.states.get("sensor.123_example_parkway_latest_bill_cost")
    assert cost_state is not None
    assert cost_state.state == "92.02"
    assert cost_state.attributes["agl_base_charge"] == 56.7
    assert cost_state.attributes["customer_service_charge"] == 5.95
    assert cost_state.attributes["sales_tax"] == 5.21
    assert cost_state.attributes["price_per_therm"] == 0.671

    meter_state = hass.states.get("sensor.123_example_parkway_latest_meter_reading")
    assert meter_state is not None
    assert meter_state.state == "1995"
    assert meter_state.attributes["state_class"] == "total_increasing"

    bal_state = hass.states.get("sensor.123_example_parkway_current_balance")
    assert bal_state is not None
    assert float(bal_state.state) == 0.0
    assert bal_state.attributes["pending_meter_read_date"] == "2026-11-20"

    bill_date_state = hass.states.get("sensor.123_example_parkway_latest_bill_date")
    assert bill_date_state is not None
    assert bill_date_state.state == "2026-11-03"

    # Reloading reads persisted bills from BillStore without re-fetching PDFs.
    mock_client.fetch_bill_pdf.reset_mock()
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_client.fetch_bill_pdf.call_count == 0

    # Reconcile with clear_cache=True re-downloads all 3 PDFs cleanly.
    await hass.services.async_call(
        DOMAIN,
        SERVICE_RECONCILE,
        {ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id, ATTR_CLEAR_CACHE: True},
        blocking=True,
    )
    assert mock_client.fetch_bill_pdf.call_count == 3

    # Diagnostics redacts credentials and utility identifiers everywhere.
    diag = await async_get_config_entry_diagnostics(hass, mock_config_entry)
    dumped = str(diag)
    for secret in (
        USERNAME,
        PASSWORD,
        ACCOUNT_ID,
        ACCOUNT_SLUG,
        MEMBER_NUMBER,
        METER_NUMBER,
        "1026600001",
    ):
        assert secret not in dumped
    assert diag["bill_count"] == 3

    # Unload and remove entry cleans up cleanly.
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    await hass.config_entries.async_remove(mock_config_entry.entry_id)


async def test_reconcile_service_validation_and_error_paths(
    hass: HomeAssistant,
    recorder_mock: object,
    mock_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Service rejects unknown/unloaded entries and surfaces refresh failures."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RECONCILE,
            {ATTR_CONFIG_ENTRY_ID: "does-not-exist"},
            blocking=True,
        )

    mock_client.view_bills.side_effect = ClientError("portal timeout")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RECONCILE,
            {ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id},
            blocking=True,
        )

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RECONCILE,
            {ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id},
            blocking=True,
        )


async def test_coordinator_handles_auth_missing_account_and_bad_pdfs(
    hass: HomeAssistant,
    recorder_mock: object,
    mock_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """AuthError, missing account, missing PDFs, and corrupt PDFs degrade cleanly."""
    mock_config_entry.add_to_hass(hass)
    mock_client.authenticate.side_effect = AuthError("expired")
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR

    mock_client.authenticate.side_effect = None
    mock_client.authenticate.return_value = [sample_accounts()[0]]
    await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY

    mock_client.authenticate.return_value = sample_accounts()
    mock_client.fetch_bill_pdf.side_effect = PdfNotAvailableError("missing pdf")
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    usage_state = hass.states.get("sensor.123_example_parkway_latest_bill_usage")
    assert usage_state is not None
    assert usage_state.state == "unknown"

    # Corrupt PDF is logged and skipped without crashing refresh.
    mock_client.fetch_bill_pdf.side_effect = None
    mock_client.fetch_bill_pdf.return_value = b"corrupt-pdf"
    await hass.services.async_call(
        DOMAIN,
        SERVICE_RECONCILE,
        {ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id},
        blocking=True,
    )
    assert mock_config_entry.state is ConfigEntryState.LOADED

    # Revised bill overwrites stored rows cleanly.
    revised_pdf = make_text_pdf(
        NORMAL_BILL_TEXT.replace("Total Gas Charges $92.02", "Total Gas Charges $95.02")
    )
    mock_client.fetch_bill_pdf.return_value = revised_pdf
    await hass.services.async_call(
        DOMAIN,
        SERVICE_RECONCILE,
        {ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id, ATTR_CLEAR_CACHE: True},
        blocking=True,
    )
    await async_wait_recording_done(hass)
    cost_state = hass.states.get("sensor.123_example_parkway_latest_bill_cost")
    assert cost_state is not None
    assert cost_state.state == "95.02"


async def test_writer_seeds_from_prior_history_on_partial_window_update(
    hass: HomeAssistant,
    recorder_mock: object,
) -> None:
    """Partial-window writes carry forward the stored cumulative sum instead of resetting."""
    series = owned_series(account_slug="10000001099", service_name="Seed Test")
    writer = StatisticsWriter(hass, entry_id="seed-test", series=series)
    usage_id = writer.by_kind(USAGE_KIND).statistic_id
    cost_id = writer.by_kind(COST_KIND).statistic_id

    h1 = datetime(2026, 9, 1, tzinfo=UTC)
    h2 = datetime(2026, 9, 2, tzinfo=UTC)
    h3 = datetime(2026, 9, 3, tzinfo=UTC)

    await writer.async_write(
        {usage_id: {h1: 2.0, h2: 3.0}, cost_id: {h1: 10.0, h2: 15.0}},
        window_start=h1,
    )
    await async_wait_recording_done(hass)

    # Write a later partial window starting at h2 where h2 is revised and h3 is added.
    await writer.async_write(
        {usage_id: {h2: 4.0, h3: 1.0}, cost_id: {h2: 20.0, h3: 5.0}},
        window_start=h2,
    )
    await async_wait_recording_done(hass)

    stats = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 8, 31, tzinfo=UTC),
        None,
        {usage_id, cost_id},
        "hour",
        None,
        {"state", "sum"},
    )
    # h1 (2.0) + revised h2 (4.0) + h3 (1.0) = 7.0 (NOT reset to 5.0!)
    assert [row["sum"] for row in stats[usage_id]] == [2.0, 6.0, 7.0]
    assert [row["sum"] for row in stats[cost_id]] == [10.0, 30.0, 35.0]

"""Poll Meridian SmartApps, parse new bill PDFs, and write Energy statistics."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ACCOUNT_SLUG,
    CONF_POLL_INTERVAL_MINUTES,
    DEFAULT_POLL_INTERVAL_MINUTES,
    DOMAIN,
)
from .meridian import (
    AccountSummary,
    AuthError,
    BillParseError,
    BillsResponse,
    ClientError,
    MeridianClient,
    ParsedBill,
    PdfNotAvailableError,
    parse_bill_pdf,
)
from .reconcile import reconcile_bills
from .store import BillStore
from .writer import COST_KIND, USAGE_KIND, StatisticsWriter, owned_series

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class MeridianData:
    """State produced by one coordinator refresh."""

    last_poll: datetime
    account: AccountSummary
    bills_response: BillsResponse
    parsed_bills: tuple[ParsedBill, ...]
    latest_bill: ParsedBill | None
    pending_meter_read_date: date | None


class MeridianCoordinator(DataUpdateCoordinator[MeridianData]):
    """Coordinates SOAP polling, PDF bill caching, and Energy statistic writes."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MeridianClient,
        zone: tzinfo,
        store: BillStore,
    ) -> None:
        """Initialize the coordinator for one service account."""
        minutes = int(
            entry.options.get(CONF_POLL_INTERVAL_MINUTES, DEFAULT_POLL_INTERVAL_MINUTES)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(minutes=minutes),
        )
        self._client = client
        self._zone = zone
        self._store = store
        self._refetch_pdfs = False
        self._writer = StatisticsWriter(
            hass,
            entry_id=entry.entry_id,
            series=owned_series(
                account_slug=entry.data[CONF_ACCOUNT_SLUG],
                service_name=entry.title,
            ),
        )

    @property
    def statistic_ids(self) -> list[str]:
        """Return the external statistic IDs owned by this entry."""
        return [one.statistic_id for one in self._writer.series]

    def request_refetch(self) -> None:
        """Ask the next refresh to re-fetch available PDFs without wiping older cache."""
        self._refetch_pdfs = True

    async def _async_update_data(self) -> MeridianData:
        username: str = self.config_entry.data[CONF_USERNAME]
        password: str = self.config_entry.data[CONF_PASSWORD]
        account_slug: str = self.config_entry.data[CONF_ACCOUNT_SLUG]
        refetch_pdfs = self._refetch_pdfs
        self._refetch_pdfs = False

        try:
            accounts = await self._client.authenticate(username, password)
        except AuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ClientError as err:
            raise UpdateFailed(str(err)) from err

        account = next(
            (one for one in accounts if one.account_slug == account_slug), None
        )
        if account is None:
            raise UpdateFailed(
                f"Configured account for entry {self.config_entry.entry_id} "
                "was not returned by portal"
            )

        try:
            bills_response = await self._client.view_bills(
                username, password, account_slug
            )
        except AuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ClientError as err:
            raise UpdateFailed(str(err)) from err

        now = dt_util.utcnow()
        cached = self._store.bills
        for summary in bills_response.bills:
            if not summary.has_pdf or summary.billing_date is None:
                continue
            if not refetch_pdfs and summary.billing_date in cached:
                continue
            try:
                pdf_bytes = await self._client.fetch_bill_pdf(
                    username,
                    password,
                    account_slug,
                    bills_response.coop_number,
                    summary.billing_date,
                    request_date=now,
                )
            except PdfNotAvailableError as err:
                _LOGGER.warning(
                    "Skipping statement PDF for %s: %s",
                    summary.billing_date.isoformat(),
                    err,
                )
                continue
            except AuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except ClientError as err:
                raise UpdateFailed(str(err)) from err

            try:
                parsed = await self.hass.async_add_executor_job(
                    parse_bill_pdf, pdf_bytes
                )
            except BillParseError as err:
                _LOGGER.warning(
                    "Could not parse statement PDF for %s: %s",
                    summary.billing_date.isoformat(),
                    err,
                )
                continue

            await self._store.async_put(summary.billing_date, parsed)
            cached[summary.billing_date] = parsed

        parsed_bills = tuple(
            sorted(cached.values(), key=lambda bill: bill.statement_date)
        )
        if parsed_bills:
            reconciled = reconcile_bills(parsed_bills, self._zone)
            if reconciled.earliest is not None:
                usage_id = self._writer.by_kind(USAGE_KIND).statistic_id
                cost_id = self._writer.by_kind(COST_KIND).statistic_id
                await self._writer.async_write(
                    {usage_id: reconciled.usage, cost_id: reconciled.cost},
                    window_start=reconciled.earliest,
                )

        pending_read = next(
            (
                summary.meter_read_date
                for summary in bills_response.bills
                if summary.billing_date is None and summary.meter_read_date is not None
            ),
            None,
        )
        latest_bill = parsed_bills[-1] if parsed_bills else None
        return MeridianData(
            last_poll=now,
            account=account,
            bills_response=bills_response,
            parsed_bills=parsed_bills,
            latest_bill=latest_bill,
            pending_meter_read_date=pending_read,
        )

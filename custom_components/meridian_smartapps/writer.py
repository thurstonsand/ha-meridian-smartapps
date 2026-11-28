"""Reconcile gas usage and cost buckets into Home Assistant external statistics."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import logging

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    StatisticsRow,
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance

from .const import CURRENCY_UNIT, DOMAIN

_LOGGER = logging.getLogger(__name__)

VOLUME_TOLERANCE = 1e-6
CURRENCY_TOLERANCE = 1e-6

USAGE_KIND = "usage"
COST_KIND = "cost"

_HISTORY_FLOOR = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, kw_only=True)
class Series:
    """One external statistic this entry owns."""

    kind: str
    statistic_id: str
    name: str
    unit_of_measurement: str
    unit_class: str | None
    tolerance: float


def owned_series(*, account_slug: str, service_name: str) -> list[Series]:
    """Return the usage (CCF) and cost (USD) statistics owned by one account."""
    prefix = f"{DOMAIN}:{account_slug}"
    return [
        Series(
            kind=USAGE_KIND,
            statistic_id=f"{prefix}_usage",
            name=f"{service_name} gas usage",
            unit_of_measurement=UnitOfVolume.CENTUM_CUBIC_FEET,
            unit_class="volume",
            tolerance=VOLUME_TOLERANCE,
        ),
        Series(
            kind=COST_KIND,
            statistic_id=f"{prefix}_cost",
            name=f"{service_name} gas cost",
            unit_of_measurement=CURRENCY_UNIT,
            unit_class=None,
            tolerance=CURRENCY_TOLERANCE,
        ),
    ]


@dataclass(frozen=True, kw_only=True)
class Row:
    """One timestamp row with its incremental state and running sum."""

    hour: datetime
    state: float
    total: float

    def as_statistic(self) -> StatisticData:
        """Convert to Home Assistant recorder StatisticData."""
        return StatisticData(start=self.hour, state=self.state, sum=self.total)


class StatisticsWriter:
    """Writes cumulative external statistics for one Meridian SmartApps account."""

    def __init__(
        self, hass: HomeAssistant, *, entry_id: str, series: Sequence[Series]
    ) -> None:
        """Initialize the writer for the owned series."""
        self._hass = hass
        self._entry_id = entry_id
        self._series = list(series)

    @property
    def series(self) -> list[Series]:
        """Return every owned series in write order."""
        return list(self._series)

    def by_kind(self, kind: str) -> Series:
        """Return one series by kind."""
        for one in self._series:
            if one.kind == kind:
                return one
        raise KeyError(kind)

    async def async_write(
        self,
        values: Mapping[str, Mapping[datetime, float]],
        *,
        window_start: datetime,
    ) -> None:
        """Write every row from window_start onward that differs from stored state.

        Seeds each series' running sum from the last stored row strictly before
        `window_start`, so updating a partial tail or re-importing after older
        bills age off the portal never resets cumulative sums to zero.
        """
        prior = await self._async_read(_HISTORY_FLOOR, window_start)
        stored = await self._async_read(window_start, None)
        usage_id = self.by_kind(USAGE_KIND).statistic_id
        stale = sorted(
            hour
            for hour in _states_of(stored.get(usage_id, []))
            if hour >= window_start and hour not in values[usage_id]
        )

        for one in self._series:
            prior_rows = prior.get(one.statistic_id, [])
            seed = float(prior_rows[-1].get("sum") or 0.0) if prior_rows else 0.0
            existing = stored.get(one.statistic_id, [])
            rows = _build_rows(
                values[one.statistic_id],
                seed=seed,
                window_start=window_start,
                stale=stale,
            )
            revised = _revisions(one, rows, existing)
            if not revised:
                _LOGGER.debug(
                    "the %s series of entry %s is already up to date",
                    one.kind,
                    self._entry_id,
                )
                continue
            _LOGGER.info(
                "the %s series of entry %s importing %d rows from %s to %s",
                one.kind,
                self._entry_id,
                len(revised),
                revised[0]["start"].isoformat(),
                revised[-1]["start"].isoformat(),
            )
            async_add_external_statistics(self._hass, _metadata(one), revised)

    async def _async_read(
        self, start: datetime, end: datetime | None
    ) -> dict[str, list[StatisticsRow]]:
        return await get_instance(self._hass).async_add_executor_job(
            statistics_during_period,
            self._hass,
            start,
            end,
            {one.statistic_id for one in self._series},
            "hour",
            None,
            {"state", "sum"},
        )


def _build_rows(
    values: Mapping[datetime, float],
    *,
    seed: float,
    window_start: datetime,
    stale: Sequence[datetime],
) -> list[Row]:
    """Build ordered cumulative rows from window_start onward."""
    stale_set = set(stale)
    total = seed
    rows: list[Row] = []
    for hour in sorted({*values, *stale_set}):
        if hour < window_start:
            continue
        state = 0.0 if hour in stale_set else values[hour]
        total += state
        rows.append(Row(hour=hour, state=state, total=total))
    return rows


def _states_of(stored: list[StatisticsRow]) -> dict[datetime, float]:
    states: dict[datetime, float] = {}
    for row in stored:
        start = row.get("start")
        state = row.get("state")
        if start is not None and state is not None:
            states[datetime.fromtimestamp(start, UTC)] = state
    return states


def _revisions(
    series: Series, rows: list[Row], stored: list[StatisticsRow]
) -> list[StatisticData]:
    by_start = {row.get("start"): row for row in stored}
    revised: list[StatisticData] = []
    for row in rows:
        before = by_start.get(row.hour.timestamp())
        if before is None:
            revised.append(row.as_statistic())
            continue
        if _differs(before.get("state"), row.state, series.tolerance) or _differs(
            before.get("sum"), row.total, series.tolerance
        ):
            revised.append(row.as_statistic())
    return revised


def _differs(before: float | None, after: float, tolerance: float) -> bool:
    if before is None:
        return True
    return abs(before - after) > tolerance


def _metadata(series: Series) -> StatisticMetaData:
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=series.name,
        source=DOMAIN,
        statistic_id=series.statistic_id,
        unit_class=series.unit_class,
        unit_of_measurement=series.unit_of_measurement,
    )

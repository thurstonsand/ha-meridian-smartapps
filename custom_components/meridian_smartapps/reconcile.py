"""Reconcile parsed monthly bills into hourly external statistic buckets.

Keeping reconciliation pure and separate from the SOAP client and recorder
writer leaves a clean seam for a future local meter reader: hourly meter
readings can supply weights for each bill's service window without changing
the client, PDF parser, config flow, or statistics writer.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from .meridian import ParsedBill

VALUE_PLACES = 6


@dataclass(frozen=True, kw_only=True)
class ReconciledSeries:
    """Usage (CCF) and cost (USD) buckets keyed by UTC top-of-hour timestamps."""

    usage: dict[datetime, float]
    cost: dict[datetime, float]
    earliest: datetime | None
    latest: datetime | None


def local_midnight(day: date, zone: tzinfo) -> datetime:
    """Return local midnight for one calendar date, expressed in UTC."""
    return datetime(day.year, day.month, day.day, tzinfo=zone).astimezone(UTC)


def _split_evenly(total: float, buckets: int) -> list[float]:
    """Split a total across N buckets so their sum matches the total exactly."""
    if buckets <= 1:
        return [round(total, VALUE_PLACES)]
    per_bucket = round(total / buckets, VALUE_PLACES)
    leading = [per_bucket] * (buckets - 1)
    remainder = round(total - per_bucket * (buckets - 1), VALUE_PLACES)
    return [*leading, remainder]


def _service_days(service_from: date, service_to: date) -> list[date]:
    """Return every calendar day covered by one bill's [service_from, service_to) span.

    Opening or minimum bills can report a zero-day span (service_from == service_to);
    those map to a single bucket on service_from.
    """
    if service_to <= service_from:
        return [service_from]
    span = (service_to - service_from).days
    return [service_from + timedelta(days=offset) for offset in range(span)]


def reconcile_bills(bills: Sequence[ParsedBill], zone: tzinfo) -> ReconciledSeries:
    """Distribute each bill's CCF usage and total cost across its service days.

    Bills touching the same local day (for example, an opening establishment-fee
    bill on move-in day and the first usage cycle beginning that same day) sum
    their contributions on that timestamp.
    """
    usage: dict[datetime, float] = {}
    cost: dict[datetime, float] = {}

    for bill in bills:
        days = _service_days(bill.service_from, bill.service_to)
        ccf_shares = _split_evenly(float(bill.ccf_used), len(days))
        cost_shares = _split_evenly(float(bill.total_charges), len(days))
        for day, ccf_share, cost_share in zip(
            days, ccf_shares, cost_shares, strict=True
        ):
            hour = local_midnight(day, zone)
            usage[hour] = round(usage.get(hour, 0.0) + ccf_share, VALUE_PLACES)
            cost[hour] = round(cost.get(hour, 0.0) + cost_share, VALUE_PLACES)

    all_hours = sorted(usage)
    return ReconciledSeries(
        usage=usage,
        cost=cost,
        earliest=all_hours[0] if all_hours else None,
        latest=all_hours[-1] if all_hours else None,
    )

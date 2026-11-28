"""Tests for reconciling monthly bills into daily/hourly Energy buckets."""

from datetime import date
from zoneinfo import ZoneInfo

import pytest

from custom_components.meridian_smartapps.meridian import parse_bill_text
from custom_components.meridian_smartapps.reconcile import (
    local_midnight,
    reconcile_bills,
)

from .conftest import NORMAL_BILL_TEXT, OCT_BILL_TEXT, OPENING_BILL_TEXT

NY = ZoneInfo("America/New_York")


def test_reconcile_empty_returns_empty_series() -> None:
    """No bills produces empty maps and no bounds."""
    series = reconcile_bills([], NY)
    assert series.usage == {}
    assert series.cost == {}
    assert series.earliest is None
    assert series.latest is None


def test_reconcile_three_bills_preserves_exact_totals_and_merges_opening_day() -> None:
    """Three sequential bills including a 0-day opening bill sum to the exact penny."""
    bills = [
        parse_bill_text(OPENING_BILL_TEXT),
        parse_bill_text(OCT_BILL_TEXT),
        parse_bill_text(NORMAL_BILL_TEXT),
    ]
    series = reconcile_bills(bills, NY)

    # 25 days (Aug 28..Sep 21) + 30 days (Sep 22..Oct 21) = 55 unique days.
    assert len(series.usage) == 55
    assert len(series.cost) == 55
    assert series.earliest == local_midnight(date(2026, 8, 28), NY)
    assert series.latest == local_midnight(date(2026, 10, 21), NY)

    # Exact totals across the whole span: 0 + 5 + 35 = 40 CCF, $206.69.
    assert sum(series.usage.values()) == pytest.approx(40.0, abs=1e-6)
    assert sum(series.cost.values()) == pytest.approx(206.69, abs=1e-6)

    # Move-in day carries both the $56.31 opening fee and 1/25 of the Oct bill.
    aug_28 = local_midnight(date(2026, 8, 28), NY)
    assert series.usage[aug_28] == pytest.approx(0.2, abs=1e-6)
    assert series.cost[aug_28] == pytest.approx(56.31 + 58.36 / 25, abs=1e-5)


def test_reconcile_across_dst_fall_back_uses_local_midnights() -> None:
    """Every service day maps to a distinct UTC top-of-hour across a DST change."""
    dst_bill_text = (
        NORMAL_BILL_TEXT.replace("09/22/2026 10/22/2026 30", "10/22/2026 11/20/2026 29")
        .replace(
            "1,960 1,995 = 35 x 1.036000 = 36.000 x 0.6710000 = $24.16",
            "1,995 2,055 = 60 x 1.036000 = 62.000 x 0.6710000 = $41.60",
        )
        .replace("Total Gas Charges $92.02", "Total Gas Charges $140.00")
    )
    series = reconcile_bills([parse_bill_text(dst_bill_text)], NY)

    # Oct 22 through Nov 19 inclusive = 29 local calendar days (Nov 1 is DST fall-back).
    assert len(series.usage) == 29
    assert sum(series.usage.values()) == pytest.approx(60.0, abs=1e-6)
    assert sum(series.cost.values()) == pytest.approx(140.00, abs=1e-6)
    assert all(hour.minute == 0 and hour.second == 0 for hour in series.usage)

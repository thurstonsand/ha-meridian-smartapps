"""Tests for statement PDF text extraction and charge parsing."""

from datetime import date

import pytest

from custom_components.meridian_smartapps.meridian import (
    BillParseError,
    ParsedBill,
    parse_bill_pdf,
    parse_bill_text,
)

from .conftest import NORMAL_BILL_TEXT, OCT_BILL_TEXT, OPENING_BILL_TEXT, make_text_pdf


def test_parse_normal_30_day_bill_pdf() -> None:
    """A full 30-day gas statement PDF parses every read, rate, and fee line."""
    pdf_bytes = make_text_pdf(NORMAL_BILL_TEXT)
    bill = parse_bill_pdf(pdf_bytes)

    assert bill.statement_date == date(2026, 11, 3)
    assert bill.due_date == date(2026, 11, 23)
    assert bill.service_from == date(2026, 9, 22)
    assert bill.service_to == date(2026, 10, 22)
    assert bill.days_of_service == 30
    assert bill.bill_type == "Normal"
    assert bill.begin_read == 1960
    assert bill.end_read == 1995
    assert bill.ccf_used == 35
    assert bill.therm_factor == 1.036
    assert bill.therms_used == 36.0
    assert bill.price_per_therm == 0.671
    assert bill.gas_charges == 24.16
    assert bill.agl_base_charge == 56.70
    assert bill.customer_service_charge == 5.95
    assert bill.other_charges == 0.0
    assert bill.sales_tax == 5.21
    assert bill.total_charges == 92.02
    assert bill.rate_plan == "Fixed"
    assert bill.rate_plan_expiration == date(2027, 8, 1)
    assert bill.dddc_factor == 2.202
    assert bill.agl_number == "1026600001"
    assert bill.meter_number == "100009998888"

    restored = ParsedBill.from_dict(bill.to_dict())
    assert restored == bill


def test_parse_opening_minimum_bill_with_establishment_fee() -> None:
    """An opening 0-day minimum bill classifies one-time fees under other_charges."""
    bill = parse_bill_text(OPENING_BILL_TEXT)

    assert bill.statement_date == date(2026, 9, 2)
    assert bill.service_from == date(2026, 8, 28)
    assert bill.service_to == date(2026, 8, 28)
    assert bill.days_of_service == 0
    assert bill.bill_type == "Minimum"
    assert bill.begin_read == 1955
    assert bill.end_read == 1955
    assert bill.ccf_used == 0
    assert bill.gas_charges == 0.0
    assert bill.agl_base_charge == 0.0
    assert bill.customer_service_charge == 5.95
    assert bill.other_charges == 50.00
    assert bill.sales_tax == 0.36
    assert bill.total_charges == 56.31
    assert bill.dddc_factor == 1.997


def test_parse_october_bill() -> None:
    """A 25-day partial cycle bill extracts the seasonal October AGL base charge."""
    bill = parse_bill_text(OCT_BILL_TEXT)

    assert bill.statement_date == date(2026, 10, 2)
    assert bill.days_of_service == 25
    assert bill.ccf_used == 5
    assert bill.agl_base_charge == 45.75
    assert bill.total_charges == 58.36


def test_parse_errors_on_corrupt_or_incomplete_bills() -> None:
    """Malformed PDFs or text missing required lines raise BillParseError."""
    with pytest.raises(BillParseError, match="Could not read"):
        parse_bill_pdf(b"not a pdf")

    with pytest.raises(BillParseError, match="Statement date"):
        parse_bill_text("empty statement")

    missing_service = NORMAL_BILL_TEXT.replace(
        "1026600001 2.202 100009998888 09/22/2026 10/22/2026 30", ""
    )
    with pytest.raises(BillParseError, match="Service period"):
        parse_bill_text(missing_service)

    missing_calc = NORMAL_BILL_TEXT.replace(
        "1,960 1,995 = 35 x 1.036000 = 36.000 x 0.6710000 = $24.16", ""
    )
    with pytest.raises(BillParseError, match="Gas calculation"):
        parse_bill_text(missing_calc)

    missing_charges = NORMAL_BILL_TEXT.replace("Total Gas Charges $92.02", "")
    with pytest.raises(BillParseError, match="Current Charges"):
        parse_bill_text(missing_charges)

"""Shared fixtures and anonymized recordings for Meridian SmartApps tests."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.meridian_smartapps.const import (
    CONF_ACCOUNT,
    CONF_ACCOUNT_SLUG,
    DOMAIN,
)
from custom_components.meridian_smartapps.meridian import (
    AccountSummary,
    BillsResponse,
    BillSummary,
)

HOST = "billing.utility.org"
USERNAME = "exampleuser"
PASSWORD = "example-password"
ACCOUNT_ID = "10000001-002"
ACCOUNT_SLUG = "10000001002"
MEMBER_NUMBER = "10000001"
METER_NUMBER = "100009998888"
SERVICE_ADDRESS = "123 EXAMPLE PARKWAY"
COOP_NUMBER = "0103"

FROZEN_NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)

NORMAL_BILL_TEXT = """\
11213
Service Location: 123 EXAMPLE PARKWAY
Phone Number: (555) 123-4567
Rate Plan:
Rate Plan Expiration:
Fixed
08/01/2027
Cycle Bill Type
702 Normal
1,960 1,995 = 35 x 1.036000 = 36.000 x 0.6710000 = $24.16
Your Account Number Statement Date Total Due Now Due Date
10000001002 11/03/2026 $92.02 11/23/2026
AGL Number DDDC Factor AGL Meter Number Service From Service To Days of Service
1026600001 2.202 100009998888 09/22/2026 10/22/2026 30
Explanation of Charges
Previous Amount Due $58.36
Payment Received on 10/22/2026 $-58.36
Current Charges
Gas Charges $24.16
AGL Base Charge For November $56.70
Customer Service Charge $5.95
Sales Tax $5.21
Total Gas Charges $92.02
"""

OCT_BILL_TEXT = """\
11115
Service Location: 123 EXAMPLE PARKWAY
Rate Plan:
Rate Plan Expiration:
Fixed
08/01/2027
Cycle Bill Type
702 Normal
1,955 1,960 = 5 x 1.036000 = 5.000 x 0.6710000 = $3.36
Your Account Number Statement Date Total Due Now Due Date
10000001002 10/02/2026 $58.36 10/22/2026
AGL Number DDDC Factor AGL Meter Number Service From Service To Days of Service
1026600001 2.202 100009998888 08/28/2026 09/22/2026 25
Explanation of Charges
Previous Amount Due $56.31
Payment Received on 09/22/2026 $-56.31
Current Charges
Gas Charges $3.36
AGL Base Charge For October $45.75
Customer Service Charge $5.95
Sales Tax $3.30
Total Gas Charges $58.36
"""

OPENING_BILL_TEXT = """\
11663
Service Location: 123 EXAMPLE PARKWAY
Rate Plan:
Rate Plan Expiration:
Fixed
08/01/2027
Cycle Bill Type
702 Minimum
1,955 1,955 = 0 x 0.000000 = 0.000 x 0.6710000 = $0.00
Your Account Number Statement Date Total Due Now Due Date
10000001002 09/02/2026 $56.31 09/22/2026
AGL Number DDDC Factor AGL Meter Number Service From Service To Days of Service
1026600001 1.997 100009998888 08/28/2026 08/28/2026 0
Explanation of Charges
Current Charges
Gas Charges $0.00
AGL Base Charge For September $0.00
Customer Establishment Fee $50.00
Customer Service Charge $5.95
Sales Tax $0.36
Total Gas Charges $56.31
"""


def make_text_pdf(text: str) -> bytes:
    """Build a minimal valid single-page PDF 1.4 containing selectable text lines."""
    ops = ["BT", "/F1 10 Tf", "36 760 Td", "12 TL"]
    for idx, line in enumerate(text.splitlines()):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({escaped}) Tj" if idx == 0 else f"T* ({escaped}) Tj")
    ops.append("ET")
    stream_bytes = "\n".join(ops).encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        (b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"),
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def sample_accounts() -> list[AccountSummary]:
    """Return two anonymized gas accounts."""
    return [
        AccountSummary(
            member_number=MEMBER_NUMBER,
            account_id="10000001-001",
            account_slug="10000001001",
            name="EXAMPLE USER",
            service_address="999 OLD STREET",
            meter="100001112222",
            balance=40.29,
            due_date=date(2026, 12, 8),
            read_date=date(2026, 11, 10),
            service_type="GAS",
            status="ACTIVE",
        ),
        AccountSummary(
            member_number=MEMBER_NUMBER,
            account_id=ACCOUNT_ID,
            account_slug=ACCOUNT_SLUG,
            name="EXAMPLE USER",
            service_address=SERVICE_ADDRESS,
            meter=METER_NUMBER,
            balance=0.0,
            due_date=date(2026, 11, 23),
            read_date=date(2026, 10, 22),
            service_type="GAS",
            status="ACTIVE",
        ),
    ]


def sample_bills_response() -> BillsResponse:
    """Return an anonymized ViewBills response with 3 posted PDFs and 1 pending read."""
    return BillsResponse(
        account_number=ACCOUNT_ID,
        coop_number=COOP_NUMBER,
        bills=(
            BillSummary(
                billing_date=None,
                due_date=None,
                meter_read_date=date(2026, 11, 20),
                ccf=0,
                bill_type="POSTED NOT BILLED",
                balance=0.0,
                has_pdf=False,
            ),
            BillSummary(
                billing_date=date(2026, 11, 3),
                due_date=date(2026, 11, 23),
                meter_read_date=date(2026, 10, 22),
                ccf=35,
                bill_type="NORMAL",
                balance=92.02,
                has_pdf=True,
            ),
            BillSummary(
                billing_date=date(2026, 10, 2),
                due_date=date(2026, 10, 22),
                meter_read_date=date(2026, 9, 22),
                ccf=5,
                bill_type="NORMAL",
                balance=58.36,
                has_pdf=True,
            ),
            BillSummary(
                billing_date=date(2026, 9, 2),
                due_date=date(2026, 9, 22),
                meter_read_date=date(2026, 8, 28),
                ccf=0,
                bill_type="MINIMUM",
                balance=56.31,
                has_pdf=True,
            ),
        ),
    )


def sample_pdfs() -> dict[date, bytes]:
    """Return valid PDFs matching the three sample posted statements."""
    return {
        date(2026, 11, 3): make_text_pdf(NORMAL_BILL_TEXT),
        date(2026, 10, 2): make_text_pdf(OCT_BILL_TEXT),
        date(2026, 9, 2): make_text_pdf(OPENING_BILL_TEXT),
    }


@pytest.fixture(autouse=True)
def enable_custom_integration_loading(request: pytest.FixtureRequest) -> None:
    """Enable loading this repository's integration whenever hass is requested."""
    if "hass" in request.fixturenames:
        if "recorder_mock" in request.fixturenames:
            request.getfixturevalue("recorder_mock")
        request.getfixturevalue("enable_custom_integrations")


@pytest.fixture(autouse=True)
def frozen_clock(request: pytest.FixtureRequest) -> None:
    """Freeze time for Home Assistant tests."""
    if "hass" in request.fixturenames:
        freezer: FrozenDateTimeFactory = request.getfixturevalue("freezer")
        freezer.move_to(FROZEN_NOW)


@pytest.fixture
def mock_client() -> Generator[AsyncMock]:
    """Patch MeridianClient everywhere the integration constructs one."""
    pdfs = sample_pdfs()

    def _fetch_pdf(
        _user: str,
        _pwd: str,
        _slug: str,
        _coop: str,
        billing_date: date,
        **_kwargs: Any,
    ) -> bytes:
        return pdfs[billing_date]

    client = AsyncMock()
    client.authenticate.return_value = sample_accounts()
    client.view_bills.return_value = sample_bills_response()
    client.fetch_bill_pdf.side_effect = _fetch_pdf

    with (
        patch(
            "custom_components.meridian_smartapps.MeridianClient", return_value=client
        ) as constructed,
        patch(
            "custom_components.meridian_smartapps.config_flow.MeridianClient",
            new=constructed,
        ),
    ):
        yield client


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a configured entry for the second sample gas account."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="123 Example Parkway",
        unique_id=ACCOUNT_SLUG,
        data={
            CONF_HOST: HOST,
            CONF_USERNAME: USERNAME,
            CONF_PASSWORD: PASSWORD,
            CONF_ACCOUNT: ACCOUNT_ID,
            CONF_ACCOUNT_SLUG: ACCOUNT_SLUG,
        },
    )

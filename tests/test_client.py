"""Tests for the Meridian SmartApps async SOAP client."""

import base64
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
import html
from typing import Any, Self, cast

import aiohttp
import pytest

from custom_components.meridian_smartapps.meridian import (
    AuthError,
    ClientError,
    MeridianClient,
    PdfNotAvailableError,
)
from custom_components.meridian_smartapps.meridian.client import (
    build_validator,
    strip_account_slug,
)

AUTH_OK_INNER = """\
<response>
  <isAuthenticated>true</isAuthenticated>
  <data>
    <mbrnbr>10000001</mbrnbr>
    <listitems>
      <listitem>
        <mbrsep>10000001-002</mbrsep>
        <name><![CDATA[EXAMPLE USER   ]]></name>
        <Acctstatus><![CDATA[ACTIVE]]></Acctstatus>
        <meter>100009998888</meter>
        <svcaddr><![CDATA[123 EXAMPLE PARKWAY   ]]></svcaddr>
        <duedate>11/23/26</duedate>
        <balance>92.02</balance>
        <readdate>10/22/26</readdate>
        <servtypedesc>GAS</servtypedesc>
      </listitem>
      <listitem>
        <mbrsep></mbrsep>
      </listitem>
    </listitems>
  </data>
</response>"""

AUTH_FAIL_INNER = (
    "<response><isAuthenticated>false</isAuthenticated>"
    "<error>Invalid username or password</error></response>"
)

VIEW_BILLS_INNER = """\
<data>
  <AccountNumber>10000001-002</AccountNumber>
  <CoopNumber>0103</CoopNumber>
  <listItems>
    <listItem>
      <BillingDate>00/00/00</BillingDate>
      <DueDate>bad-date</DueDate>
      <MeterReadDate>11/20/26</MeterReadDate>
      <TotalKWH></TotalKWH>
      <BillType>POSTED NOT BILLED </BillType>
      <Balance></Balance>
      <BillExitFlag>0</BillExitFlag>
    </listItem>
    <listItem>
      <BillingDate>11/03/26</BillingDate>
      <DueDate>02/31/26</DueDate>
      <MeterReadDate>10/22/26</MeterReadDate>
      <TotalKWH> 35</TotalKWH>
      <BillType>NORMAL </BillType>
      <Balance> 92.02 </Balance>
      <BillExitFlag>1</BillExitFlag>
    </listItem>
  </listItems>
</data>"""


def _wrap_soap(action: str, inner_text: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        "<soap:Body>"
        f'<{action}Response xmlns="http://tempuri.org/">'
        f"<{action}Result>{html.escape(inner_text)}</{action}Result>"
        f"</{action}Response>"
        "</soap:Body></soap:Envelope>"
    )


@dataclass
class _FakeResponse:
    status: int
    body: str

    async def text(self) -> str:
        return self.body

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeSession:
    def __init__(
        self, responder: Callable[[str, bytes, dict[str, str]], _FakeResponse]
    ) -> None:
        self._responder = responder

    def post(self, url: str, *, data: bytes, headers: dict[str, str]) -> _FakeResponse:
        return self._responder(url, data, headers)


def _client_with(
    responder: Callable[[str, bytes, dict[str, str]], _FakeResponse],
) -> MeridianClient:
    session = cast("aiohttp.ClientSession", cast("Any", _FakeSession(responder)))
    return MeridianClient(session, "billing.utility.org")


def test_strip_account_slug_and_validator() -> None:
    """Validator produces unique base64 tokens and account slug strips separators."""
    assert strip_account_slug(" 33367551-002 ") == "33367551002"
    first = build_validator("exampleuser")
    second = build_validator("exampleuser")
    assert first != second
    raw = base64.b64decode(first)
    assert len(raw) == 12 + len(b"exampleuser") + 16


async def test_authenticate_and_view_bills_and_pdf() -> None:
    """AuthenticateNew, ViewBills, and GetPdfInByteFormat decode structured responses."""
    seen_actions: list[str] = []
    pdf_payload = b"%PDF-1.4\nfake-bill\n%%EOF"

    def respond(url: str, data: bytes, headers: dict[str, str]) -> _FakeResponse:
        assert url == "https://billing.utility.org/SmartApps2.0/Service.asmx"
        action = headers["SOAPAction"].strip('"').rsplit("/", maxsplit=1)[-1]
        seen_actions.append(action)
        body = data.decode("utf-8")
        assert "<SEDCSmartAppHeader" in body
        assert "<Validator>" in body
        if action == "AuthenticateNew":
            return _FakeResponse(200, _wrap_soap(action, AUTH_OK_INNER))
        if action == "ViewBills":
            assert "<mbrsep>10000001002</mbrsep>" in body
            return _FakeResponse(200, _wrap_soap(action, VIEW_BILLS_INNER))
        if action == "GetPdfInByteFormat":
            assert "<coopNumber>0103</coopNumber>" in body
            assert "<BillingDate>2026-11-03T00:00:00</BillingDate>" in body
            b64 = base64.b64encode(pdf_payload).decode("ascii")
            return _FakeResponse(200, _wrap_soap(action, b64))
        return _FakeResponse(404, "not found")

    client = _client_with(respond)
    accounts = await client.authenticate("exampleuser", "secret")
    assert len(accounts) == 1
    acc = accounts[0]
    assert acc.member_number == "10000001"
    assert acc.account_id == "10000001-002"
    assert acc.account_slug == "10000001002"
    assert acc.service_address == "123 EXAMPLE PARKWAY"
    assert acc.meter == "100009998888"
    assert acc.balance == 92.02
    assert acc.due_date == date(2026, 11, 23)
    assert acc.read_date == date(2026, 10, 22)
    assert acc.service_type == "GAS"

    bills = await client.view_bills("exampleuser", "secret", "10000001002")
    assert bills.coop_number == "0103"
    assert len(bills.bills) == 2
    assert bills.bills[0].billing_date is None
    assert bills.bills[0].due_date is None
    assert bills.bills[0].meter_read_date == date(2026, 11, 20)
    assert bills.bills[0].ccf == 0
    assert bills.bills[0].balance == 0.0
    assert bills.bills[0].has_pdf is False
    assert bills.bills[1].billing_date == date(2026, 11, 3)
    assert bills.bills[1].due_date is None
    assert bills.bills[1].ccf == 35
    assert bills.bills[1].balance == 92.02
    assert bills.bills[1].has_pdf is True

    raw_pdf = await client.fetch_bill_pdf(
        "exampleuser",
        "secret",
        "10000001002",
        "0103",
        date(2026, 11, 3),
        request_date=datetime(2026, 11, 28, 12, 0, 0),
    )
    assert raw_pdf == pdf_payload
    assert seen_actions == ["AuthenticateNew", "ViewBills", "GetPdfInByteFormat"]


async def test_auth_error_and_transport_errors() -> None:
    """Bad credentials raise AuthError; HTTP/SOAP/XML/PDF errors raise typed errors."""
    mode = {"case": "auth_fail"}

    def respond(_url: str, _data: bytes, headers: dict[str, str]) -> _FakeResponse:
        action = headers["SOAPAction"].strip('"').rsplit("/", maxsplit=1)[-1]
        case = mode["case"]
        if case == "auth_fail":
            return _FakeResponse(200, _wrap_soap(action, AUTH_FAIL_INNER))
        if case == "http_401":
            return _FakeResponse(401, "Unauthorized")
        if case == "http_500":
            return _FakeResponse(500, "Internal error")
        if case == "soap_fault":
            return _FakeResponse(
                200,
                (
                    '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
                    "<soap:Body><soap:Fault><faultstring>Bad request</faultstring></soap:Fault>"
                    "</soap:Body></soap:Envelope>"
                ),
            )
        if case == "bad_xml":
            return _FakeResponse(200, "<not-closed")
        if case == "missing_result":
            return _FakeResponse(
                200,
                '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body/></soap:Envelope>',
            )
        if case == "view_auth_error":
            return _FakeResponse(
                200, _wrap_soap(action, "<data><error>Invalid login</error></data>")
            )
        if case == "view_generic_error":
            return _FakeResponse(
                200, _wrap_soap(action, "<data><error>Database down</error></data>")
            )
        if case == "pdf_xml_error":
            return _FakeResponse(
                200, _wrap_soap(action, "<data><edit>No PDF File</edit></data>")
            )
        if case == "pdf_bad_b64":
            return _FakeResponse(200, _wrap_soap(action, "%%%not-base64%%%"))
        if case == "pdf_not_pdf":
            return _FakeResponse(
                200,
                _wrap_soap(action, base64.b64encode(b"plain text").decode("ascii")),
            )
        if case == "network_err":
            raise aiohttp.ClientConnectionError("connection dropped")
        return _FakeResponse(404, "")

    client = _client_with(respond)

    with pytest.raises(AuthError, match="Invalid username"):
        await client.authenticate("u", "bad")

    mode["case"] = "http_401"
    with pytest.raises(AuthError, match="HTTP 401"):
        await client.authenticate("u", "p")

    mode["case"] = "http_500"
    with pytest.raises(ClientError, match="HTTP 500"):
        await client.authenticate("u", "p")

    mode["case"] = "soap_fault"
    with pytest.raises(ClientError, match="Bad request"):
        await client.authenticate("u", "p")

    mode["case"] = "bad_xml"
    with pytest.raises(ClientError, match="Malformed XML"):
        await client.authenticate("u", "p")

    mode["case"] = "missing_result"
    with pytest.raises(ClientError, match="missing AuthenticateNewResult"):
        await client.authenticate("u", "p")

    mode["case"] = "view_auth_error"
    with pytest.raises(AuthError, match="Invalid login"):
        await client.view_bills("u", "p", "10000001002")

    mode["case"] = "view_generic_error"
    with pytest.raises(ClientError, match="Database down"):
        await client.view_bills("u", "p", "10000001002")

    mode["case"] = "pdf_xml_error"
    with pytest.raises(PdfNotAvailableError):
        await client.fetch_bill_pdf("u", "p", "10000001002", "0103", date(2026, 11, 3))

    mode["case"] = "pdf_bad_b64"
    with pytest.raises(PdfNotAvailableError):
        await client.fetch_bill_pdf("u", "p", "10000001002", "0103", date(2026, 11, 3))

    mode["case"] = "pdf_not_pdf"
    with pytest.raises(PdfNotAvailableError):
        await client.fetch_bill_pdf("u", "p", "10000001002", "0103", date(2026, 11, 3))

    mode["case"] = "network_err"
    with pytest.raises(ClientError, match="request failed"):
        await client.authenticate("u", "p")

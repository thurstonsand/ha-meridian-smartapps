"""Async SOAP client for Meridian Cooperative (SEDC) SmartApps 2.0."""

import asyncio
import base64
from datetime import date, datetime
import html
import os
from xml.etree.ElementTree import Element, ParseError

import aiohttp
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import defusedxml.ElementTree as DefusedET

from .models import AccountSummary, BillsResponse, BillSummary

SOAP_NAMESPACE = "http://tempuri.org/"
SERVICE_PATH = "/SmartApps2.0/Service.asmx"
APP_VERSION = "1.789.0039"
DEVICE_TYPE = "ANDROID"
REQUEST_TIMEOUT_SECONDS = 30

# Obfuscated key material used by Meridian SmartApps 2.0's SEDCSmartAppHeader
# Validator field (AES-128-GCM over the username).
_OBFUSCATED_KEY_BYTES = bytes(
    [
        0x70,
        0x76,
        0x76,
        0x70,
        0x75,
        0x76,
        0x70,
        0x75,
        0x76,
        0x70,
        0x7A,
        0x72,
        0x73,
        0x75,
        0x7A,
        0x70,
        0x7A,
        0x72,
        0x70,
        0x77,
        0x70,
        0x70,
        0x77,
        0x72,
        0x70,
        0x76,
        0x7A,
    ]
)
_XOR_MASK = 66


class ClientError(Exception):
    """Raised on transport, HTTP, or unexpected SOAP response errors."""


class AuthError(ClientError):
    """Raised when the portal rejects credentials."""


class PdfNotAvailableError(ClientError):
    """Raised when the portal reports no PDF for a requested billing date."""


def _derive_validator_key() -> bytes:
    """Derive the 16-byte AES key used for the SOAP Validator header."""
    digits = bytes(byte ^ _XOR_MASK for byte in _OBFUSCATED_KEY_BYTES).decode("utf-8")
    number = int(digits)
    chars: list[str] = []
    while number >= 100:
        chars.append(chr(number % 1000))
        number //= 1000
    if number > 0:
        chars.append(chr(number))
    raw = "".join(reversed(chars)).encode("utf-8")
    key = bytearray(16)
    key[: min(len(raw), 16)] = raw[:16]
    return bytes(key)


_VALIDATOR_KEY = _derive_validator_key()


def build_validator(username: str) -> str:
    """Return a fresh base64 AES-128-GCM Validator token for the SOAP header."""
    iv = os.urandom(12)
    ciphertext = AESGCM(_VALIDATOR_KEY).encrypt(iv, username.encode("utf-8"), None)
    return base64.b64encode(iv + ciphertext).decode("ascii")


def strip_account_slug(account_id: str) -> str:
    """Strip dashes and whitespace from a member separator id (e.g. 33367551-002)."""
    return account_id.replace("-", "").replace(" ", "").strip()


class MeridianClient:
    """Stateless async client for one Meridian SmartApps host."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        *,
        hardware_id: str = "ha-meridian-smartapps",
    ) -> None:
        """Initialize the client for a bare portal host name."""
        self._session = session
        self._url = f"https://{host}{SERVICE_PATH}"
        self._hardware_id = hardware_id

    async def authenticate(self, username: str, password: str) -> list[AccountSummary]:
        """Authenticate and return every service account visible to this login."""
        body = (
            f'<AuthenticateNew xmlns="{SOAP_NAMESPACE}">'
            "<loginUser>"
            f"<UserId>{html.escape(username)}</UserId>"
            f"<Password>{html.escape(password)}</Password>"
            "<NotifyId></NotifyId>"
            "<OSVersion>16</OSVersion>"
            "<PushNotifyType>FCM</PushNotifyType>"
            "</loginUser>"
            "</AuthenticateNew>"
        )
        inner = await self._call("AuthenticateNew", body, username, password)
        root = _parse_xml(inner, context="AuthenticateNew")
        if _text(root, "isAuthenticated").lower() != "true":
            message = (
                _text(root, "error")
                or _text(root, "edit")
                or _text(root, "message")
                or "Authentication failed"
            )
            raise AuthError(message)

        member_number = _text(root, ".//mbrnbr")
        accounts: list[AccountSummary] = []
        for item in root.findall(".//listitem"):
            account_id = _text(item, "mbrsep")
            if not account_id:
                continue
            accounts.append(
                AccountSummary(
                    member_number=member_number,
                    account_id=account_id,
                    account_slug=strip_account_slug(account_id),
                    name=_text(item, "name"),
                    service_address=_text(item, "svcaddr"),
                    meter=_text(item, "meter"),
                    balance=_parse_float(_text(item, "balance")),
                    due_date=_parse_short_date(_text(item, "duedate")),
                    read_date=_parse_short_date(_text(item, "readdate")),
                    service_type=_text(item, "servtypedesc") or _text(item, "ServType"),
                    status=_text(item, "Acctstatus"),
                )
            )
        return accounts

    async def view_bills(
        self, username: str, password: str, account_slug: str
    ) -> BillsResponse:
        """Fetch the billing history rows and co-op number for one account."""
        body = (
            f'<ViewBills xmlns="{SOAP_NAMESPACE}">'
            f"<mbrsep>{html.escape(account_slug)}</mbrsep>"
            "</ViewBills>"
        )
        inner = await self._call("ViewBills", body, username, password)
        root = _parse_xml(inner, context="ViewBills")
        _raise_if_payload_error(root)

        bills = [
            BillSummary(
                billing_date=_parse_short_date(_text(item, "BillingDate")),
                due_date=_parse_short_date(_text(item, "DueDate")),
                meter_read_date=_parse_short_date(_text(item, "MeterReadDate")),
                ccf=_parse_int(_text(item, "TotalKWH")),
                bill_type=_text(item, "BillType"),
                balance=_parse_float(_text(item, "Balance")),
                has_pdf=_text(item, "BillExitFlag") == "1",
            )
            for item in root.findall(".//listItem")
        ]
        return BillsResponse(
            account_number=_text(root, "AccountNumber"),
            coop_number=_text(root, "CoopNumber"),
            bills=tuple(bills),
        )

    async def fetch_bill_pdf(
        self,
        username: str,
        password: str,
        account_slug: str,
        coop_number: str,
        billing_date: date,
        *,
        request_date: datetime | None = None,
    ) -> bytes:
        """Fetch the raw PDF statement bytes for one posted billing date."""
        req_ts = (
            request_date.strftime("%Y-%m-%dT%H:%M:%S")
            if request_date is not None
            else f"{billing_date.isoformat()}T00:00:00"
        )
        body = (
            f'<GetPdfInByteFormat xmlns="{SOAP_NAMESPACE}">'
            f"<mbrsep>{html.escape(account_slug)}</mbrsep>"
            f"<BillingDate>{billing_date.isoformat()}T00:00:00</BillingDate>"
            f"<coopNumber>{html.escape(coop_number)}</coopNumber>"
            f"<Date>{req_ts}</Date>"
            "</GetPdfInByteFormat>"
        )
        inner = await self._call("GetPdfInByteFormat", body, username, password)
        stripped = inner.strip()
        if stripped.startswith("<"):
            raise PdfNotAvailableError(
                f"No PDF returned for {billing_date.isoformat()}"
            )
        try:
            pdf_bytes = base64.b64decode(stripped, validate=True)
        except ValueError as err:
            raise PdfNotAvailableError(
                f"Unexpected non-PDF payload for {billing_date.isoformat()}"
            ) from err
        if not pdf_bytes.startswith(b"%PDF-"):
            raise PdfNotAvailableError(
                f"Decoded payload for {billing_date.isoformat()} is not a PDF"
            )
        return pdf_bytes

    async def _call(
        self, action: str, body_xml: str, username: str, password: str
    ) -> str:
        validator = build_validator(username)
        envelope = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
            ' xmlns:xsd="http://www.w3.org/2001/XMLSchema"'
            ' xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
            "<soap:Header>"
            f'<SEDCSmartAppHeader xmlns="{SOAP_NAMESPACE}">'
            f"<Username>{html.escape(username)}</Username>"
            f"<Password>{html.escape(password)}</Password>"
            "<Profile></Profile>"
            f"<Version>{APP_VERSION}</Version>"
            f"<HardwareID>{html.escape(self._hardware_id)}</HardwareID>"
            f"<DeviceType>{DEVICE_TYPE}</DeviceType>"
            f"<Validator>{html.escape(validator)}</Validator>"
            "</SEDCSmartAppHeader>"
            "</soap:Header>"
            f"<soap:Body>{body_xml}</soap:Body>"
            "</soap:Envelope>"
        )
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": f'"{SOAP_NAMESPACE}{action}"',
        }
        try:
            async with (
                asyncio.timeout(REQUEST_TIMEOUT_SECONDS),
                self._session.post(
                    self._url, data=envelope.encode("utf-8"), headers=headers
                ) as response,
            ):
                text = await response.text()
                if response.status in (401, 403):
                    raise AuthError(
                        f"SOAP {action} rejected credentials (HTTP {response.status})"
                    )
                if response.status >= 400:
                    raise ClientError(
                        f"SOAP {action} failed with HTTP {response.status}"
                    )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ClientError(f"SOAP {action} request failed: {err}") from err

        return _extract_soap_result(text, action)


def _extract_soap_result(envelope_xml: str, action: str) -> str:
    root = _parse_xml(envelope_xml, context=f"{action} envelope")
    for elem in root.iter():
        if elem.tag.endswith("Fault"):
            fault = _text(elem, ".//faultstring") or "SOAP fault"
            raise ClientError(f"SOAP {action} fault: {fault}")
    expected = f"{action}Result"
    for elem in root.iter():
        if elem.tag.endswith(expected):
            return elem.text or ""
    raise ClientError(f"SOAP {action} response missing {expected}")


def _parse_xml(raw: str, *, context: str) -> Element:
    try:
        return DefusedET.fromstring(raw)  # pyright: ignore[reportUnknownMemberType]
    except ParseError as err:
        raise ClientError(f"Malformed XML in {context}: {err}") from err


def _raise_if_payload_error(root: Element) -> None:
    error = _text(root, "error") or _text(root, ".//error")
    if error:
        if "invalid" in error.lower() or "auth" in error.lower():
            raise AuthError(error)
        raise ClientError(error)


def _text(element: Element, path: str) -> str:
    node = element.find(path)
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _parse_float(value: str) -> float:
    cleaned = value.replace(",", "").replace("$", "").strip()
    if not cleaned:
        return 0.0
    return float(cleaned)


def _parse_int(value: str) -> int:
    cleaned = value.replace(",", "").strip()
    if not cleaned:
        return 0
    return int(float(cleaned))


def _parse_short_date(value: str) -> date | None:
    cleaned = value.strip()
    if not cleaned or cleaned == "00/00/00":
        return None
    parts = cleaned.split("/")
    if len(parts) != 3:
        return None
    month, day, year = (int(part) for part in parts)
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None

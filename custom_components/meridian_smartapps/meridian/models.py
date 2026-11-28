"""Data models returned by the Meridian SmartApps SOAP service and PDF parser."""

from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True, kw_only=True)
class AccountSummary:
    """One service account returned by AuthenticateNew."""

    member_number: str
    account_id: str
    account_slug: str
    name: str
    service_address: str
    meter: str
    balance: float
    due_date: date | None
    read_date: date | None
    service_type: str
    status: str


@dataclass(frozen=True, kw_only=True)
class BillSummary:
    """One row from ViewBills."""

    billing_date: date | None
    due_date: date | None
    meter_read_date: date | None
    ccf: int
    bill_type: str
    balance: float
    has_pdf: bool


@dataclass(frozen=True, kw_only=True)
class BillsResponse:
    """The account metadata and bill list returned by ViewBills."""

    account_number: str
    coop_number: str
    bills: tuple[BillSummary, ...]


@dataclass(frozen=True, kw_only=True)
class ParsedBill:
    """Structured usage and charge breakdown parsed from one statement PDF."""

    statement_date: date
    due_date: date | None
    service_from: date
    service_to: date
    days_of_service: int
    bill_type: str
    begin_read: int
    end_read: int
    ccf_used: int
    therm_factor: float
    therms_used: float
    price_per_therm: float
    gas_charges: float
    agl_base_charge: float
    customer_service_charge: float
    other_charges: float
    sales_tax: float
    total_charges: float
    rate_plan: str | None = None
    rate_plan_expiration: date | None = None
    dddc_factor: float | None = None
    agl_number: str | None = None
    meter_number: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the parsed bill into JSON-safe primitives for HA storage."""
        return {
            "statement_date": self.statement_date.isoformat(),
            "due_date": None if self.due_date is None else self.due_date.isoformat(),
            "service_from": self.service_from.isoformat(),
            "service_to": self.service_to.isoformat(),
            "days_of_service": self.days_of_service,
            "bill_type": self.bill_type,
            "begin_read": self.begin_read,
            "end_read": self.end_read,
            "ccf_used": self.ccf_used,
            "therm_factor": self.therm_factor,
            "therms_used": self.therms_used,
            "price_per_therm": self.price_per_therm,
            "gas_charges": self.gas_charges,
            "agl_base_charge": self.agl_base_charge,
            "customer_service_charge": self.customer_service_charge,
            "other_charges": self.other_charges,
            "sales_tax": self.sales_tax,
            "total_charges": self.total_charges,
            "rate_plan": self.rate_plan,
            "rate_plan_expiration": (
                None
                if self.rate_plan_expiration is None
                else self.rate_plan_expiration.isoformat()
            ),
            "dddc_factor": self.dddc_factor,
            "agl_number": self.agl_number,
            "meter_number": self.meter_number,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ParsedBill:
        """Restore a parsed bill from HA storage."""
        due_raw = data.get("due_date")
        exp_raw = data.get("rate_plan_expiration")
        return cls(
            statement_date=date.fromisoformat(str(data["statement_date"])),
            due_date=None if due_raw is None else date.fromisoformat(str(due_raw)),
            service_from=date.fromisoformat(str(data["service_from"])),
            service_to=date.fromisoformat(str(data["service_to"])),
            days_of_service=int(data["days_of_service"]),
            bill_type=str(data["bill_type"]),
            begin_read=int(data["begin_read"]),
            end_read=int(data["end_read"]),
            ccf_used=int(data["ccf_used"]),
            therm_factor=float(data["therm_factor"]),
            therms_used=float(data["therms_used"]),
            price_per_therm=float(data["price_per_therm"]),
            gas_charges=float(data["gas_charges"]),
            agl_base_charge=float(data["agl_base_charge"]),
            customer_service_charge=float(data["customer_service_charge"]),
            other_charges=float(data["other_charges"]),
            sales_tax=float(data["sales_tax"]),
            total_charges=float(data["total_charges"]),
            rate_plan=(
                None if data.get("rate_plan") is None else str(data["rate_plan"])
            ),
            rate_plan_expiration=(
                None if exp_raw is None else date.fromisoformat(str(exp_raw))
            ),
            dddc_factor=(
                None if data.get("dddc_factor") is None else float(data["dddc_factor"])
            ),
            agl_number=(
                None if data.get("agl_number") is None else str(data["agl_number"])
            ),
            meter_number=(
                None if data.get("meter_number") is None else str(data["meter_number"])
            ),
        )

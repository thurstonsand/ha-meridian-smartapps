"""Parse True Natural Gas / Meridian SmartApps statement PDFs."""

from datetime import date
import io
import re

from pypdf import PdfReader

from .models import ParsedBill


class BillParseError(ValueError):
    """Raised when a statement PDF does not contain the expected fields."""


_STATEMENT_RE = re.compile(
    r"^\d+\s+(\d{2}/\d{2}/\d{4})\s+-?\$-?[\d,]+\.\d{2}\s+(\d{2}/\d{2}/\d{4})\s*$",
    re.MULTILINE,
)
_SERVICE_RE = re.compile(
    r"^(\d+)\s+([\d.]+)\s+(\d+)\s+(\d{2}/\d{2}/\d{4})\s+(\d{2}/\d{2}/\d{4})\s+(\d+)\s*$",
    re.MULTILINE,
)
_CALC_RE = re.compile(
    r"^([\d,]+)\s+([\d,]+)\s*=\s*([\d,]+)\s*x\s*([\d.]+)\s*=\s*([\d,]+\.\d+|[\d,]+)\s*x\s*([\d.]+)\s*=\s*(-?\$-?[\d,]+\.\d{2})\s*$",
    re.MULTILINE,
)
_CYCLE_BILL_TYPE_RE = re.compile(
    r"^\d{3}\s+(Normal|Minimum|Final|Estimated|Corrected|Adjusted)\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_MONEY_LINE_RE = re.compile(r"^(.+?)\s+(-?\$-?[\d,]+\.\d{2})\s*$")


def _parse_mdy(value: str) -> date:
    month, day, year = value.split("/")
    return date(int(year), int(month), int(day))


def _parse_int(value: str) -> int:
    return int(value.replace(",", ""))


def _parse_float(value: str) -> float:
    return float(value.replace(",", ""))


def _parse_money(value: str) -> float:
    cleaned = value.replace("$", "").replace(",", "").strip()
    return float(cleaned)


def parse_bill_pdf(pdf_bytes: bytes) -> ParsedBill:
    """Extract text from a statement PDF and parse its structured fields."""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages = list(reader.pages)
        text = "\n".join(page.extract_text() or "" for page in pages)
    except Exception as err:
        raise BillParseError(f"Could not read statement PDF: {err}") from err
    if not pages:
        raise BillParseError("Statement PDF contains no pages")
    return parse_bill_text(text)


def parse_bill_text(text: str) -> ParsedBill:
    """Parse extracted statement text into a structured ParsedBill."""
    stmt_match = _STATEMENT_RE.search(text)
    if stmt_match is None:
        raise BillParseError("Statement date line not found in bill text")
    statement_date = _parse_mdy(stmt_match.group(1))
    due_date = _parse_mdy(stmt_match.group(2))

    service_match = _SERVICE_RE.search(text)
    if service_match is None:
        raise BillParseError("Service period line not found in bill text")
    agl_number = service_match.group(1)
    dddc_factor = float(service_match.group(2))
    meter_number = service_match.group(3)
    service_from = _parse_mdy(service_match.group(4))
    service_to = _parse_mdy(service_match.group(5))
    days_of_service = int(service_match.group(6))

    calc_match = _CALC_RE.search(text)
    if calc_match is None:
        raise BillParseError("Gas calculation line not found in bill text")
    begin_read = _parse_int(calc_match.group(1))
    end_read = _parse_int(calc_match.group(2))
    ccf_used = _parse_int(calc_match.group(3))
    therm_factor = float(calc_match.group(4))
    therms_used = _parse_float(calc_match.group(5))
    price_per_therm = float(calc_match.group(6))
    calc_gas_charges = _parse_money(calc_match.group(7))

    type_match = _CYCLE_BILL_TYPE_RE.search(text)
    bill_type = type_match.group(1).title() if type_match else "Normal"

    rate_plan, rate_plan_expiration = _parse_rate_plan(text)
    charges = _parse_charges(text, default_gas_charges=calc_gas_charges)

    return ParsedBill(
        statement_date=statement_date,
        due_date=due_date,
        service_from=service_from,
        service_to=service_to,
        days_of_service=days_of_service,
        bill_type=bill_type,
        begin_read=begin_read,
        end_read=end_read,
        ccf_used=ccf_used,
        therm_factor=therm_factor,
        therms_used=therms_used,
        price_per_therm=price_per_therm,
        gas_charges=charges["gas_charges"],
        agl_base_charge=charges["agl_base_charge"],
        customer_service_charge=charges["customer_service_charge"],
        other_charges=charges["other_charges"],
        sales_tax=charges["sales_tax"],
        total_charges=charges["total_charges"],
        rate_plan=rate_plan,
        rate_plan_expiration=rate_plan_expiration,
        dddc_factor=dddc_factor,
        agl_number=agl_number,
        meter_number=meter_number,
    )


def _parse_rate_plan(text: str) -> tuple[str | None, date | None]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    rate_plan: str | None = None
    expiration: date | None = None
    for idx, line in enumerate(lines):
        if line == "Rate Plan:" and idx + 1 < len(lines):
            next_line = lines[idx + 1]
            if next_line == "Rate Plan Expiration:" and idx + 3 < len(lines):
                rate_plan = lines[idx + 2]
                exp_candidate = lines[idx + 3]
                if re.fullmatch(r"\d{2}/\d{2}/\d{4}", exp_candidate):
                    expiration = _parse_mdy(exp_candidate)
            elif not next_line.endswith(":"):
                rate_plan = next_line
        elif line.startswith("Rate Plan:") and len(line) > len("Rate Plan:"):
            rate_plan = line.removeprefix("Rate Plan:").strip() or None
        elif line.startswith("Rate Plan Expiration:"):
            rest = line.removeprefix("Rate Plan Expiration:").strip()
            if re.fullmatch(r"\d{2}/\d{2}/\d{4}", rest):
                expiration = _parse_mdy(rest)
    return rate_plan, expiration


def _parse_charges(text: str, *, default_gas_charges: float) -> dict[str, float]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    in_current = False
    gas_charges: float | None = None
    agl_base_charge = 0.0
    customer_service_charge = 0.0
    other_charges = 0.0
    sales_tax = 0.0
    total_charges: float | None = None

    for line in lines:
        if line == "Current Charges":
            in_current = True
            continue
        if not in_current:
            continue
        match = _MONEY_LINE_RE.match(line)
        if match is None:
            continue
        label = match.group(1).strip()
        amount = _parse_money(match.group(2))
        lower = label.lower()
        if lower == "total gas charges":
            total_charges = amount
            break
        if lower == "gas charges":
            gas_charges = round((gas_charges or 0.0) + amount, 2)
        elif lower.startswith("agl base charge"):
            agl_base_charge = round(agl_base_charge + amount, 2)
        elif lower == "customer service charge":
            customer_service_charge = round(customer_service_charge + amount, 2)
        elif lower == "sales tax":
            sales_tax = round(sales_tax + amount, 2)
        else:
            other_charges = round(other_charges + amount, 2)

    if total_charges is None:
        raise BillParseError("Current Charges / Total Gas Charges section not found")

    resolved_gas = default_gas_charges if gas_charges is None else gas_charges
    return {
        "gas_charges": resolved_gas,
        "agl_base_charge": agl_base_charge,
        "customer_service_charge": customer_service_charge,
        "other_charges": other_charges,
        "sales_tax": sales_tax,
        "total_charges": total_charges,
    }

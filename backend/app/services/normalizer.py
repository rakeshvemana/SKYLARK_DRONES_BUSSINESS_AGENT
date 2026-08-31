"""
Data resilience layer.

Real monday.com boards imported from spreadsheet exports are messy in
predictable ways -- this module handles the ones we actually found in the
Skylark Drones sample data (see Decision Log for the full list):

  * A duplicated header row leaking into the data as a normal item.
  * Blank / missing values on almost every column (nulls, not zeros).
  * Numbers stored as text with commas, currency-ish noise, or a trailing
    unit ("5360 HA" instead of 5360).
  * Free-text status/category fields with inconsistent casing and typos
    ("BIlled" vs "Billed", "June" vs "Jun").
  * Dates in multiple textual formats once round-tripped through monday.com
    Date columns / text columns.

Nothing here throws on bad data -- everything degrades to `None` plus a
recorded data-quality note, so the agent can tell the user "I don't have a
close date for 12 of 44 matching deals" instead of crashing or silently
guessing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from dateutil import parser as dateparser

# ---------------------------------------------------------------------- #
# generic helpers
# ---------------------------------------------------------------------- #

_NUMBER_RE = re.compile(r"-?[0-9][0-9,]*\.?[0-9]*")
_MONTH_ALIASES = {
    "jan": "January", "january": "January",
    "feb": "February", "february": "February",
    "mar": "March", "march": "March",
    "apr": "April", "april": "April",
    "may": "May",
    "jun": "June", "june": "June",
    "jul": "July", "july": "July",
    "aug": "August", "august": "August",
    "sep": "September", "sept": "September", "september": "September",
    "oct": "October", "october": "October",
    "nov": "November", "november": "November",
    "dec": "December", "december": "December",
}

# Known typo / casing corrections observed in the raw data. Extend freely --
# this is intentionally a plain dict rather than fuzzy matching so
# corrections are predictable and auditable.
_STATUS_CORRECTIONS = {
    "billed": "Billed",
    "bIlled".lower(): "Billed",
    "not billed yet": "Not billed yet",
    "partially billed": "Partially Billed",
    "fully billed": "Fully Billed",
    "update required": "Update Required",
    "not billable": "Not Billable",
    "stuck": "Stuck",
    "open": "Open",
    "closed": "Closed",
    "completed": "Completed",
    "not started": "Not Started",
    "ongoing": "Ongoing",
    "pause / struck": "Paused / Stuck",
    "partial completed": "Partially Completed",
    "details pending from client": "Details Pending From Client",
    "executed until current month": "Executed Until Current Month",
}


def is_missing(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def clean_text(value) -> str | None:
    if is_missing(value):
        return None
    return re.sub(r"\s+", " ", str(value)).strip()


def parse_number(value) -> tuple[float | None, str | None]:
    """
    Returns (numeric_value, unit_suffix). Handles plain numbers, comma
    thousands separators, and a trailing unit like "5360 HA" -> (5360.0, "HA").
    Returns (None, None) if nothing numeric could be found.
    """
    if is_missing(value):
        return None, None
    if isinstance(value, (int, float)):
        return float(value), None
    text = str(value).strip()
    match = _NUMBER_RE.search(text)
    if not match:
        return None, None
    num_str = match.group(0).replace(",", "")
    try:
        num = float(num_str)
    except ValueError:
        return None, None
    remainder = (text[: match.start()] + text[match.end():]).strip()
    unit = remainder or None
    return num, unit


def parse_date(value) -> str | None:
    """Best-effort parse to ISO 'YYYY-MM-DD'. Returns None if unparseable/blank."""
    if is_missing(value):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    text = str(value).strip()
    try:
        dt = dateparser.parse(text, dayfirst=False, fuzzy=True, default=datetime(1970, 1, 1))
        return dt.date().isoformat()
    except (ValueError, OverflowError):
        return None


def normalize_month_name(value) -> str | None:
    text = clean_text(value)
    if text is None:
        return None
    key = text.lower().strip(".")
    return _MONTH_ALIASES.get(key, text.title())


def canonicalize_category(value) -> str | None:
    text = clean_text(value)
    if text is None:
        return None
    key = text.lower()
    if key in _STATUS_CORRECTIONS:
        return _STATUS_CORRECTIONS[key]
    return text


# ---------------------------------------------------------------------- #
# quality tracking
# ---------------------------------------------------------------------- #

@dataclass
class DataQualityReport:
    board: str
    total_rows_seen: int = 0
    rows_dropped_as_header_leak: int = 0
    rows_dropped_as_blank: int = 0
    usable_rows: int = 0
    null_counts: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "board": self.board,
            "total_rows_seen": self.total_rows_seen,
            "rows_dropped_as_header_leak": self.rows_dropped_as_header_leak,
            "rows_dropped_as_blank": self.rows_dropped_as_blank,
            "usable_rows": self.usable_rows,
            "null_counts": self.null_counts,
            "notes": self.notes,
        }


def _looks_like_header_leak(row: dict, key_fields: list[str]) -> bool:
    """A spreadsheet header row that got imported as a normal item -- every
    key field's value equals that field's own column title."""
    hits = 0
    for f in key_fields:
        v = row.get(f)
        if isinstance(v, str) and v.strip().lower() == f.strip().lower():
            hits += 1
    return hits >= max(2, len(key_fields) - 1)


def _is_effectively_blank(row: dict, ignore_keys: set[str]) -> bool:
    return all(is_missing(v) for k, v in row.items() if k not in ignore_keys)


# ---------------------------------------------------------------------- #
# board-specific normalizers
# ---------------------------------------------------------------------- #

DEAL_KEY_FIELDS = ["Deal Name", "Deal Status", "Deal Stage", "Sector/service"]
DEAL_DATE_FIELDS = ["Close Date (A)", "Tentative Close Date", "Created Date"]
DEAL_NUMBER_FIELDS = ["Masked Deal value"]
DEAL_CATEGORY_FIELDS = ["Deal Status", "Closure Probability", "Deal Stage", "Sector/service", "Product deal"]


def normalize_deals(raw_rows: list[dict]) -> tuple[list[dict], DataQualityReport]:
    report = DataQualityReport(board="Deals")
    report.total_rows_seen = len(raw_rows)
    clean_rows: list[dict] = []

    for row in raw_rows:
        if _looks_like_header_leak(row, DEAL_KEY_FIELDS):
            report.rows_dropped_as_header_leak += 1
            continue
        if _is_effectively_blank(row, {"__id", "__name"}):
            report.rows_dropped_as_blank += 1
            continue

        clean = {
            "id": row.get("__id"),
            "deal_name": clean_text(row.get("Deal Name")) or clean_text(row.get("__name")),
            "owner_code": clean_text(row.get("Owner code")),
            "client_code": clean_text(row.get("Client Code")),
            "status": canonicalize_category(row.get("Deal Status")),
            "stage": clean_text(row.get("Deal Stage")),
            "closure_probability": canonicalize_category(row.get("Closure Probability")),
            "product": clean_text(row.get("Product deal")),
            "sector": clean_text(row.get("Sector/service")),
        }

        clean["deal_value"], _ = parse_number(row.get("Masked Deal value"))
        clean["close_date_actual"] = parse_date(row.get("Close Date (A)"))
        clean["tentative_close_date"] = parse_date(row.get("Tentative Close Date"))
        clean["created_date"] = parse_date(row.get("Created Date"))

        for field_name, source in [
            ("deal_name", "Deal Name"), ("owner_code", "Owner code"),
            ("client_code", "Client Code"), ("status", "Deal Status"),
            ("deal_value", "Masked Deal value"), ("sector", "Sector/service"),
        ]:
            if clean.get(field_name) is None:
                report.null_counts[source] = report.null_counts.get(source, 0) + 1

        clean_rows.append(clean)

    report.usable_rows = len(clean_rows)
    if report.rows_dropped_as_header_leak:
        report.notes.append(
            f"{report.rows_dropped_as_header_leak} row(s) were a duplicated header row that leaked into the "
            f"board as data -- excluded automatically."
        )
    if report.null_counts.get("Masked Deal value"):
        report.notes.append(
            f"{report.null_counts['Masked Deal value']} deal(s) have no value entered -- excluded from revenue "
            f"totals, called out separately in counts."
        )
    if report.null_counts.get("Deal Status"):
        report.notes.append(f"{report.null_counts['Deal Status']} deal(s) have no status set.")
    return clean_rows, report


WO_KEY_FIELDS = ["Deal name masked", "Execution Status", "Sector", "Type of Work"]
WO_DATE_FIELDS = [
    "Data Delivery Date", "Date of PO/LOI", "Probable Start Date", "Probable End Date", "Last invoice date",
]
WO_MONEY_FIELDS = [
    "Amount in Rupees (Excl of GST) (Masked)", "Amount in Rupees (Incl of GST) (Masked)",
    "Billed Value in Rupees (Excl of GST.) (Masked)", "Billed Value in Rupees (Incl of GST.) (Masked)",
    "Collected Amount in Rupees (Incl of GST.) (Masked)", "Amount to be billed in Rs. (Exl. of GST) (Masked)",
    "Amount to be billed in Rs. (Incl. of GST) (Masked)", "Amount Receivable (Masked)",
]


def normalize_work_orders(raw_rows: list[dict]) -> tuple[list[dict], DataQualityReport]:
    report = DataQualityReport(board="Work Orders")
    report.total_rows_seen = len(raw_rows)
    clean_rows: list[dict] = []

    for row in raw_rows:
        if _looks_like_header_leak(row, WO_KEY_FIELDS):
            report.rows_dropped_as_header_leak += 1
            continue
        if _is_effectively_blank(row, {"__id", "__name"}):
            report.rows_dropped_as_blank += 1
            continue

        qty_po_val, qty_po_unit = parse_number(row.get("Quantities as per PO"))

        clean = {
            "id": row.get("__id"),
            "deal_name": clean_text(row.get("Deal name masked")) or clean_text(row.get("__name")),
            "customer_code": clean_text(row.get("Customer Name Code")),
            "serial_no": clean_text(row.get("Serial #")),
            "nature_of_work": clean_text(row.get("Nature of Work")),
            "execution_status": canonicalize_category(row.get("Execution Status")),
            "document_type": clean_text(row.get("Document Type")),
            "bd_kam_owner_code": clean_text(row.get("BD/KAM Personnel code")),
            "sector": clean_text(row.get("Sector")),
            "type_of_work": clean_text(row.get("Type of Work")),
            "software_platform": clean_text(row.get("Is any Skylark software platform part of the client deliverables in this deal?")),
            "invoice_status": canonicalize_category(row.get("Invoice Status")),
            "wo_status_billed": canonicalize_category(row.get("WO Status (billed)")),
            "billing_status": canonicalize_category(row.get("Billing Status")),
            "actual_billing_month": normalize_month_name(row.get("Actual Billing Month")),
            "last_executed_month": normalize_month_name(row.get("Last executed month of recurring project")),
            "ar_priority": clean_text(row.get("AR Priority account")),
            "qty_per_po_value": qty_po_val,
            "qty_per_po_unit": qty_po_unit,
        }

        clean["data_delivery_date"] = parse_date(row.get("Data Delivery Date"))
        clean["po_loi_date"] = parse_date(row.get("Date of PO/LOI"))
        clean["probable_start_date"] = parse_date(row.get("Probable Start Date"))
        clean["probable_end_date"] = parse_date(row.get("Probable End Date"))
        clean["last_invoice_date"] = parse_date(row.get("Last invoice date"))

        money_key_map = {
            "Amount in Rupees (Excl of GST) (Masked)": "amount_excl_gst",
            "Amount in Rupees (Incl of GST) (Masked)": "amount_incl_gst",
            "Billed Value in Rupees (Excl of GST.) (Masked)": "billed_value_excl_gst",
            "Billed Value in Rupees (Incl of GST.) (Masked)": "billed_value_incl_gst",
            "Collected Amount in Rupees (Incl of GST.) (Masked)": "collected_amount_incl_gst",
            "Amount to be billed in Rs. (Exl. of GST) (Masked)": "amount_to_be_billed_excl_gst",
            "Amount to be billed in Rs. (Incl. of GST) (Masked)": "amount_to_be_billed_incl_gst",
            "Amount Receivable (Masked)": "amount_receivable",
        }
        for source, dest in money_key_map.items():
            val, _ = parse_number(row.get(source))
            clean[dest] = val
            if val is None:
                report.null_counts[source] = report.null_counts.get(source, 0) + 1

        for field_name, source in [
            ("deal_name", "Deal name masked"), ("execution_status", "Execution Status"),
            ("sector", "Sector"), ("amount_incl_gst", "Amount in Rupees (Incl of GST) (Masked)"),
        ]:
            if clean.get(field_name) is None:
                report.null_counts[source] = report.null_counts.get(source, 0) + 1

        clean_rows.append(clean)

    report.usable_rows = len(clean_rows)
    if report.null_counts.get("Collected Amount in Rupees (Incl of GST.) (Masked)"):
        report.notes.append(
            f"{report.null_counts['Collected Amount in Rupees (Incl of GST.) (Masked)']} work order(s) have no "
            f"collected-amount entry -- treated as not yet collected, not as zero-value work."
        )
    if report.null_counts.get("Execution Status"):
        report.notes.append(f"{report.null_counts['Execution Status']} work order(s) have no execution status set.")
    return clean_rows, report

from app.services.normalizer import (
    canonicalize_category,
    normalize_deals,
    normalize_month_name,
    normalize_work_orders,
    parse_date,
    parse_number,
)


def test_parse_number_plain():
    assert parse_number(1234) == (1234.0, None)
    assert parse_number("1,234.50") == (1234.5, None)


def test_parse_number_with_unit_suffix():
    val, unit = parse_number("5360 HA")
    assert val == 5360.0
    assert unit == "HA"


def test_parse_number_blank():
    assert parse_number("") == (None, None)
    assert parse_number(None) == (None, None)


def test_parse_date_variants():
    assert parse_date("2025-05-16 00:00:00") == "2025-05-16"
    assert parse_date("") is None
    assert parse_date(None) is None


def test_canonicalize_typo_correction():
    assert canonicalize_category("BIlled") == "Billed"
    assert canonicalize_category("billed") == "Billed"
    assert canonicalize_category("Some Other Value") == "Some Other Value"


def test_normalize_month_name():
    assert normalize_month_name("june") == "June"
    assert normalize_month_name("Dec") == "December"


def test_normalize_deals_drops_header_leak_row():
    rows = [
        {
            "__id": "1", "__name": "Header Leak",
            "Deal Name": "Deal Name", "Deal Status": "Deal Status",
            "Deal Stage": "Deal Stage", "Sector/service": "Sector/service",
        },
        {
            "__id": "2", "__name": "Naruto",
            "Deal Name": "Naruto", "Owner code": "OWNER_001", "Client Code": "COMPANY089",
            "Deal Status": "Open", "Deal Stage": "B. Sales Qualified Leads",
            "Closure Probability": "High", "Masked Deal value": "489360",
            "Sector/service": "Mining", "Created Date": "2025-12-26 00:00:00",
        },
    ]
    clean, report = normalize_deals(rows)
    assert report.rows_dropped_as_header_leak == 1
    assert len(clean) == 1
    assert clean[0]["deal_name"] == "Naruto"
    assert clean[0]["deal_value"] == 489360.0
    assert clean[0]["sector"] == "Mining"


def test_normalize_deals_handles_missing_value_gracefully():
    rows = [{
        "__id": "3", "__name": "Sasuke",
        "Deal Name": "Sasuke", "Deal Status": "Open", "Deal Stage": "B. Sales Qualified Leads",
        "Sector/service": "Mining", "Masked Deal value": "",
    }]
    clean, report = normalize_deals(rows)
    assert clean[0]["deal_value"] is None
    assert report.null_counts.get("Masked Deal value") == 1


def test_normalize_work_orders_parses_mixed_quantity_units():
    rows = [{
        "__id": "1", "__name": "Scooby-Doo",
        "Deal name masked": "Scooby-Doo", "Customer Name Code": "WOCOMPANY_002",
        "Serial #": "SDPLDEAL-075", "Execution Status": "Completed", "Sector": "Mining",
        "Type of Work": "Raw images/videography", "Quantities as per PO": "5360 HA",
        "Amount in Rupees (Excl of GST) (Masked)": "264398.08",
        "Amount in Rupees (Incl of GST) (Masked)": "311989.7344",
    }]
    clean, report = normalize_work_orders(rows)
    assert clean[0]["qty_per_po_value"] == 5360.0
    assert clean[0]["qty_per_po_unit"] == "HA"
    assert clean[0]["amount_incl_gst"] == 311989.7344


def test_normalize_work_orders_billing_status_typo_fixed():
    rows = [{
        "__id": "2", "__name": "SpongeBob",
        "Deal name masked": "SpongeBob", "Sector": "Powerline", "Execution Status": "Completed",
        "Billing Status": "BIlled",
    }]
    clean, _ = normalize_work_orders(rows)
    assert clean[0]["billing_status"] == "Billed"

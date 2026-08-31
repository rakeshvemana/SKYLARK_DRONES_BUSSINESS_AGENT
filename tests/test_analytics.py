"""
Analytics functions tested against synthetic normalized rows (monkeypatching
data_service so no real monday.com call happens) -- this proves the
aggregation math is correct independent of the LLM/agent layer.
"""
from app.services import analytics


def _deal(**over):
    base = {
        "id": "1", "deal_name": "X", "owner_code": "OWNER_001", "client_code": "C1",
        "status": "Open", "stage": "B. Sales Qualified Leads", "closure_probability": "High",
        "product": "Hardware", "sector": "Mining", "deal_value": 100000.0,
        "close_date_actual": None, "tentative_close_date": None, "created_date": "2025-06-01",
    }
    base.update(over)
    return base


def _wo(**over):
    base = {
        "id": "1", "deal_name": "X", "customer_code": "WC1", "serial_no": "S1",
        "nature_of_work": "One time Project", "execution_status": "Completed",
        "document_type": "Purchase Order", "bd_kam_owner_code": "OWNER_001", "sector": "Mining",
        "type_of_work": "Survey", "software_platform": "NONE", "invoice_status": "Fully Billed",
        "wo_status_billed": "Closed", "billing_status": "Billed", "actual_billing_month": "June",
        "last_executed_month": None, "ar_priority": None, "qty_per_po_value": 10.0, "qty_per_po_unit": None,
        "data_delivery_date": None, "po_loi_date": None, "probable_start_date": None,
        "probable_end_date": "2024-01-01", "last_invoice_date": None,
        "amount_excl_gst": 1000.0, "amount_incl_gst": 1180.0, "billed_value_excl_gst": 1000.0,
        "billed_value_incl_gst": 1180.0, "collected_amount_incl_gst": 1180.0,
        "amount_to_be_billed_excl_gst": 0.0, "amount_to_be_billed_incl_gst": 0.0,
        "amount_receivable": 0.0,
    }
    base.update(over)
    return base


class FakeReport:
    notes = []
    def as_dict(self):
        return {"notes": []}


def test_pipeline_summary_groups_by_sector_open_only(monkeypatch):
    deals = [
        _deal(sector="Mining", status="Open", deal_value=100),
        _deal(sector="Mining", status="Open", deal_value=200),
        _deal(sector="Powerline", status="Won", deal_value=999),  # excluded: not Open
        _deal(sector=None, status="Open", deal_value=50),
    ]
    monkeypatch.setattr(analytics, "get_deals", lambda: (deals, FakeReport()))
    result = analytics.pipeline_summary(group_by="sector")
    assert result["breakdown"]["Mining"]["total_value"] == 300
    assert result["breakdown"]["Mining"]["count"] == 2
    assert "(unspecified)" in result["breakdown"]
    assert "Powerline" not in result["breakdown"]


def test_revenue_summary_computes_collection_rate(monkeypatch):
    wos = [
        _wo(billed_value_incl_gst=1000.0, collected_amount_incl_gst=500.0, amount_receivable=500.0),
        _wo(billed_value_incl_gst=1000.0, collected_amount_incl_gst=None, amount_receivable=1000.0),
    ]
    monkeypatch.setattr(analytics, "get_work_orders", lambda: (wos, FakeReport()))
    result = analytics.revenue_summary()
    assert result["total_billed_incl_gst"] == 2000.0
    assert result["total_collected_incl_gst"] == 500.0
    assert result["collection_rate_pct_of_billed"] == 25.0
    assert result["data_quality"]["missing_value_counts_by_field"]["collected_amount_incl_gst"] == 1


def test_delivery_risk_flags_overdue_incomplete(monkeypatch):
    wos = [
        _wo(probable_end_date="2020-01-01", execution_status="Ongoing"),  # overdue
        _wo(probable_end_date="2099-01-01", execution_status="Ongoing"),  # future, not overdue
        _wo(probable_end_date="2020-01-01", execution_status="Completed"),  # done, not overdue
        _wo(probable_end_date=None, execution_status="Ongoing"),  # unknown, excluded
    ]
    monkeypatch.setattr(analytics, "get_work_orders", lambda: (wos, FakeReport()))
    result = analytics.delivery_risk_report()
    assert result["overdue_incomplete_count"] == 1


def test_query_deals_filters_and_reports_missing_value(monkeypatch):
    deals = [
        _deal(sector="Mining", deal_value=100),
        _deal(sector="Mining", deal_value=None),
        _deal(sector="Powerline", deal_value=500),
    ]
    monkeypatch.setattr(analytics, "get_deals", lambda: (deals, FakeReport()))
    result = analytics.query_deals(sector="Mining")
    assert result["matched_count"] == 2
    assert result["data_quality"]["deals_missing_value_in_match"] == 1

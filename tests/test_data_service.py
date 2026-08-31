"""
Verifies the board-role auto-detection in data_service: if the two
configured board IDs are transposed (Deals id actually points at the Work
Orders board and vice versa), we should still resolve roles correctly by
column fingerprint rather than trusting configuration order blindly.
"""
from app.services import data_service
from app.services.monday_client import monday_client


DEALS_COLUMNS = [{"title": t} for t in [
    "Deal Name", "Owner code", "Deal Status", "Deal Stage", "Closure Probability", "Tentative Close Date",
]]
WO_COLUMNS = [{"title": t} for t in [
    "Serial #", "Execution Status", "Billing Status", "Invoice Status", "Sector",
]]


def test_resolves_roles_when_configured_order_is_correct(monkeypatch):
    data_service._resolved_ids = None
    monkeypatch.setattr(data_service.settings, "MONDAY_DEALS_BOARD_ID", "111")
    monkeypatch.setattr(data_service.settings, "MONDAY_WORK_ORDERS_BOARD_ID", "222")

    def fake_schema(board_id):
        return DEALS_COLUMNS if board_id == "111" else WO_COLUMNS

    monkeypatch.setattr(monday_client, "get_board_schema", fake_schema)
    roles = data_service._resolve_board_roles()
    assert roles == {"deals": "111", "work_orders": "222"}


def test_resolves_roles_when_configured_order_is_swapped(monkeypatch):
    data_service._resolved_ids = None
    # Deliberately configured backwards: the "deals" env var actually points at
    # the Work Orders board, and vice versa.
    monkeypatch.setattr(data_service.settings, "MONDAY_DEALS_BOARD_ID", "222")
    monkeypatch.setattr(data_service.settings, "MONDAY_WORK_ORDERS_BOARD_ID", "111")

    def fake_schema(board_id):
        return WO_COLUMNS if board_id == "222" else DEALS_COLUMNS

    monkeypatch.setattr(monday_client, "get_board_schema", fake_schema)
    roles = data_service._resolve_board_roles()
    # Should self-correct: real deals board is "111", real work orders board is "222"
    assert roles == {"deals": "111", "work_orders": "222"}

"""
Glues MondayClient (raw board reads) + normalizer (cleaning) together, and
caches the *cleaned* rows for a short window so a single chat turn that
needs several tool calls doesn't refetch/reclean from monday.com every time.

This is the only place tool functions in analytics.py should go through to
get data -- never straight to monday_client -- so cleaning is applied
consistently everywhere.

Role auto-detection: MONDAY_DEALS_BOARD_ID / MONDAY_WORK_ORDERS_BOARD_ID tell
us *which two boards* to read, but not reliably *which is which* -- a board
can be renamed, and a person configuring the two IDs by hand can transpose
them. Rather than silently misreading (a "Deals" query run against the Work
Orders board would just look like an empty/garbage result -- confusing and
hard to debug), we fingerprint each configured board by the column titles
that are unique to each source spreadsheet and resolve roles from that,
falling back to the configured order only if the fingerprint is inconclusive.
"""
from __future__ import annotations

import time

from app.config import settings
from app.services.monday_client import monday_client
from app.services.normalizer import (
    DataQualityReport,
    normalize_deals,
    normalize_work_orders,
)

_cache: dict[str, tuple[float, list[dict], DataQualityReport]] = {}
_resolved_ids: dict[str, str] | None = None

# Column titles that only ever appear on one of the two boards -- used to
# fingerprint "which configured board id is actually which board" instead of
# trusting env-var naming blindly.
_DEALS_FINGERPRINT = {"Deal Name", "Deal Stage", "Closure Probability", "Tentative Close Date"}
_WORK_ORDERS_FINGERPRINT = {"Serial #", "Execution Status", "Billing Status", "Invoice Status"}


def _resolve_board_roles() -> dict[str, str]:
    global _resolved_ids
    if _resolved_ids is not None:
        return _resolved_ids

    configured_deals = settings.MONDAY_DEALS_BOARD_ID
    configured_wo = settings.MONDAY_WORK_ORDERS_BOARD_ID

    try:
        cols_a = {c["title"] for c in monday_client.get_board_schema(configured_deals)}
        cols_b = {c["title"] for c in monday_client.get_board_schema(configured_wo)}
    except Exception:
        # Can't reach monday.com to fingerprint -- fall back to configured order;
        # get_board_items will raise its own clear error when actually fetched.
        _resolved_ids = {"deals": configured_deals, "work_orders": configured_wo}
        return _resolved_ids

    score_a_deals = len(cols_a & _DEALS_FINGERPRINT)
    score_a_wo = len(cols_a & _WORK_ORDERS_FINGERPRINT)
    score_b_deals = len(cols_b & _DEALS_FINGERPRINT)
    score_b_wo = len(cols_b & _WORK_ORDERS_FINGERPRINT)

    # board "a" (configured as deals) looks more like work orders, and board "b"
    # (configured as work orders) looks more like deals -> the two ids are swapped.
    if score_a_wo > score_a_deals and score_b_deals > score_b_wo:
        _resolved_ids = {"deals": configured_wo, "work_orders": configured_deals}
    else:
        _resolved_ids = {"deals": configured_deals, "work_orders": configured_wo}
    return _resolved_ids


def _get(board_key: str, role: str, normalize_fn, force_refresh: bool = False):
    cached = _cache.get(board_key)
    if not force_refresh and cached and time.time() - cached[0] < settings.BOARD_CACHE_TTL_SECONDS:
        return cached[1], cached[2]

    board_id = _resolve_board_roles()[role]
    raw_rows = monday_client.get_board_items(board_id, force_refresh=force_refresh)
    clean_rows, report = normalize_fn(raw_rows)
    _cache[board_key] = (time.time(), clean_rows, report)
    return clean_rows, report


def get_deals(force_refresh: bool = False) -> tuple[list[dict], DataQualityReport]:
    return _get("deals", "deals", normalize_deals, force_refresh)


def get_work_orders(force_refresh: bool = False) -> tuple[list[dict], DataQualityReport]:
    return _get("work_orders", "work_orders", normalize_work_orders, force_refresh)


def refresh_all():
    global _resolved_ids
    _resolved_ids = None
    monday_client.invalidate_cache()
    get_deals(force_refresh=True)
    get_work_orders(force_refresh=True)

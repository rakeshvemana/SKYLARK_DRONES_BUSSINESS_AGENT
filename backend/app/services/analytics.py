"""
Business-intelligence query functions. These are exposed to the LLM as
"tools" (see agent.py) -- the model decides which of these to call, with
which filters, to answer a founder's question. Every function pulls fresh
(cache-window-bounded) data from monday.com via data_service, never from a
hardcoded copy.

Each function returns a dict with:
  - the requested aggregation/rows
  - a `data_quality` block noting how many matching records were excluded
    or incomplete for the specific fields this query used, so the agent can
    surface caveats instead of presenting numbers as gospel.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime

from app.services.data_service import get_deals, get_work_orders

WON_STATUSES = {"won"}
OPEN_STATUSES = {"open"}
LOST_STATUSES = {"dead", "on hold"}
CLOSED_WO_STATUSES = {"completed", "closed", "fully billed"}


def _in_range(d: str | None, date_from: str | None, date_to: str | None) -> bool:
    if d is None:
        return False
    if date_from and d < date_from:
        return False
    if date_to and d > date_to:
        return False
    return True


def _matches(value: str | None, wanted: str | None) -> bool:
    if wanted is None:
        return True
    if value is None:
        return False
    return value.strip().lower() == wanted.strip().lower()


def _round(x):
    return round(x, 2) if isinstance(x, (int, float)) else x


# ---------------------------------------------------------------------- #
# Deals / pipeline
# ---------------------------------------------------------------------- #

def query_deals(
    sector: str | None = None,
    stage: str | None = None,
    status: str | None = None,
    owner_code: str | None = None,
    created_after: str | None = None,
    created_before: str | None = None,
    min_value: float | None = None,
    limit: int = 50,
) -> dict:
    """List/filter individual deals from the Deals board."""
    deals, report = get_deals()
    missing_value = 0
    rows = []
    for d in deals:
        if not _matches(d["sector"], sector):
            continue
        if not _matches(d["stage"], stage):
            continue
        if not _matches(d["status"], status):
            continue
        if not _matches(d["owner_code"], owner_code):
            continue
        if created_after or created_before:
            if not _in_range(d["created_date"], created_after, created_before):
                continue
        if d["deal_value"] is None:
            missing_value += 1
        elif min_value is not None and d["deal_value"] < min_value:
            continue
        rows.append(d)

    rows_sorted = sorted(rows, key=lambda r: (r["deal_value"] or 0), reverse=True)
    return {
        "matched_count": len(rows),
        "deals": rows_sorted[:limit],
        "truncated": len(rows) > limit,
        "data_quality": {
            "deals_missing_value_in_match": missing_value,
            "board_notes": report.notes,
        },
    }


def pipeline_summary(
    group_by: str = "sector",
    sector: str | None = None,
    status: str | None = None,
    created_after: str | None = None,
    created_before: str | None = None,
) -> dict:
    """
    Aggregate open-pipeline deal value and count grouped by 'sector', 'stage',
    'owner_code', or 'closure_probability'. Defaults to only Open deals unless
    a specific status is requested.
    """
    valid_groups = {"sector", "stage", "owner_code", "closure_probability", "status"}
    if group_by not in valid_groups:
        group_by = "sector"

    deals, report = get_deals()
    groups: dict[str, dict] = defaultdict(lambda: {"count": 0, "total_value": 0.0, "missing_value_count": 0})
    missing_group_key = 0

    for d in deals:
        if status:
            if not _matches(d["status"], status):
                continue
        else:
            if (d["status"] or "").strip().lower() not in OPEN_STATUSES:
                continue
        if not _matches(d["sector"], sector):
            continue
        if created_after or created_before:
            if not _in_range(d["created_date"], created_after, created_before):
                continue

        key = d.get(group_by) or d.get("stage" if group_by == "status" else group_by)
        if group_by == "status":
            key = d["status"]
        if key is None:
            missing_group_key += 1
            key = "(unspecified)"

        g = groups[key]
        g["count"] += 1
        if d["deal_value"] is None:
            g["missing_value_count"] += 1
        else:
            g["total_value"] += d["deal_value"]

    result = {
        k: {"count": v["count"], "total_value": _round(v["total_value"]), "missing_value_count": v["missing_value_count"]}
        for k, v in sorted(groups.items(), key=lambda kv: kv[1]["total_value"], reverse=True)
    }
    return {
        "group_by": group_by,
        "filter_status": status or "Open (default)",
        "breakdown": result,
        "data_quality": {
            "deals_with_no_group_key": missing_group_key,
            "board_notes": report.notes,
        },
    }


# ---------------------------------------------------------------------- #
# Work orders / delivery + revenue
# ---------------------------------------------------------------------- #

def query_work_orders(
    sector: str | None = None,
    execution_status: str | None = None,
    invoice_status: str | None = None,
    customer_code: str | None = None,
    limit: int = 50,
) -> dict:
    """List/filter individual work orders from the Work Orders board."""
    wos, report = get_work_orders()
    rows = [
        w for w in wos
        if _matches(w["sector"], sector)
        and _matches(w["execution_status"], execution_status)
        and _matches(w["invoice_status"], invoice_status)
        and _matches(w["customer_code"], customer_code)
    ]
    rows_sorted = sorted(rows, key=lambda r: (r["amount_incl_gst"] or 0), reverse=True)
    return {
        "matched_count": len(rows),
        "work_orders": rows_sorted[:limit],
        "truncated": len(rows) > limit,
        "data_quality": {"board_notes": report.notes},
    }


def revenue_summary(sector: str | None = None) -> dict:
    """
    Revenue picture from the Work Orders board: billed value, collected
    value, and outstanding receivables, optionally filtered by sector.
    Amounts are GST-inclusive unless noted.
    """
    wos, report = get_work_orders()
    totals = {"amount_incl_gst": 0.0, "billed_value_incl_gst": 0.0, "collected_amount_incl_gst": 0.0, "amount_receivable": 0.0}
    counts_missing = defaultdict(int)
    matched = 0

    for w in wos:
        if not _matches(w["sector"], sector):
            continue
        matched += 1
        for key in totals:
            val = w.get(key)
            if val is None:
                counts_missing[key] += 1
            else:
                totals[key] += val

    collection_rate = None
    if totals["billed_value_incl_gst"] > 0:
        collection_rate = round(100 * totals["collected_amount_incl_gst"] / totals["billed_value_incl_gst"], 1)

    return {
        "matched_work_orders": matched,
        "total_contract_value_incl_gst": _round(totals["amount_incl_gst"]),
        "total_billed_incl_gst": _round(totals["billed_value_incl_gst"]),
        "total_collected_incl_gst": _round(totals["collected_amount_incl_gst"]),
        "total_receivable_incl_gst": _round(totals["amount_receivable"]),
        "collection_rate_pct_of_billed": collection_rate,
        "data_quality": {
            "missing_value_counts_by_field": dict(counts_missing),
            "board_notes": report.notes,
        },
    }


def sector_performance() -> dict:
    """Combined view per sector: open pipeline value (Deals) vs. contract/billed/collected value (Work Orders)."""
    deals, deals_report = get_deals()
    wos, wo_report = get_work_orders()

    sectors: dict[str, dict] = defaultdict(lambda: {
        "open_pipeline_value": 0.0, "open_pipeline_count": 0,
        "won_deal_value": 0.0, "won_deal_count": 0,
        "wo_contract_value_incl_gst": 0.0, "wo_billed_incl_gst": 0.0,
        "wo_collected_incl_gst": 0.0, "wo_receivable_incl_gst": 0.0,
        "wo_count": 0,
    })

    for d in deals:
        sector = d["sector"] or "(unspecified)"
        s = sectors[sector]
        status = (d["status"] or "").strip().lower()
        if status in OPEN_STATUSES:
            s["open_pipeline_count"] += 1
            s["open_pipeline_value"] += d["deal_value"] or 0
        elif status in WON_STATUSES:
            s["won_deal_count"] += 1
            s["won_deal_value"] += d["deal_value"] or 0

    for w in wos:
        sector = w["sector"] or "(unspecified)"
        s = sectors[sector]
        s["wo_count"] += 1
        s["wo_contract_value_incl_gst"] += w["amount_incl_gst"] or 0
        s["wo_billed_incl_gst"] += w["billed_value_incl_gst"] or 0
        s["wo_collected_incl_gst"] += w["collected_amount_incl_gst"] or 0
        s["wo_receivable_incl_gst"] += w["amount_receivable"] or 0

    breakdown = {k: {kk: _round(vv) for kk, vv in v.items()} for k, v in sectors.items()}
    return {
        "by_sector": dict(sorted(breakdown.items(), key=lambda kv: kv[1]["wo_contract_value_incl_gst"], reverse=True)),
        "data_quality": {"deal_notes": deals_report.notes, "work_order_notes": wo_report.notes},
    }


def delivery_risk_report() -> dict:
    """
    Work orders that look operationally at risk: probable end date already
    passed but execution isn't marked complete/closed, or invoice status
    flagged 'Stuck'.
    """
    wos, report = get_work_orders()
    today = date.today().isoformat()
    overdue = []
    stuck_billing = []

    for w in wos:
        end = w.get("probable_end_date")
        status = (w.get("execution_status") or "").strip().lower()
        if end and end < today and status not in CLOSED_WO_STATUSES and status != "":
            overdue.append(w)
        if (w.get("invoice_status") or "").strip().lower() == "stuck":
            stuck_billing.append(w)

    return {
        "overdue_incomplete_count": len(overdue),
        "overdue_incomplete": overdue[:25],
        "stuck_billing_count": len(stuck_billing),
        "stuck_billing": stuck_billing[:25],
        "data_quality": {
            "note": "Work orders with no probable end date on file cannot be evaluated for overdue status and are excluded from this list.",
            "board_notes": report.notes,
        },
    }


def data_quality_overview() -> dict:
    """Return the current data-quality report for both boards (freshness + completeness)."""
    deals, deals_report = get_deals()
    wos, wo_report = get_work_orders()
    return {"deals_board": deals_report.as_dict(), "work_orders_board": wo_report.as_dict()}


def leadership_update_brief(
    date_from: str | None = None,
    date_to: str | None = None,
    sector: str | None = None,
) -> dict:
    """
    Build the structured numbers behind a leadership-update summary: pipeline
    snapshot, revenue/collections snapshot, delivery risks, and data caveats,
    optionally scoped to a date range (deal created_date) and/or sector. The
    agent turns this into prose -- this function only guarantees the
    underlying numbers are correct and sourced live from monday.com.
    """
    pipeline = pipeline_summary(group_by="sector", sector=sector, created_after=date_from, created_before=date_to)
    revenue = revenue_summary(sector=sector)
    risk = delivery_risk_report()
    quality = data_quality_overview()

    return {
        "period": {"from": date_from, "to": date_to},
        "sector_filter": sector,
        "pipeline": pipeline,
        "revenue": revenue,
        "delivery_risk": {
            "overdue_incomplete_count": risk["overdue_incomplete_count"],
            "stuck_billing_count": risk["stuck_billing_count"],
        },
        "data_quality": quality,
    }

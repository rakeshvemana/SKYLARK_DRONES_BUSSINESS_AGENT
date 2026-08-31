"""
Conversational BI agent: a tool-calling loop against an OpenAI-compatible
chat completions API (Groq by default -- see config.py). The model decides
which analytics functions to call and with what filters; this file only
wires the model to those functions and manages per-session chat history.

Why tool-calling instead of, say, letting the model write SQL/pandas itself:
the model never sees raw board rows in bulk, which keeps token usage low and
means every number in the final answer traces back to a function in
analytics.py that we can unit test independently of the LLM.
"""
from __future__ import annotations

import json
import time

from openai import OpenAI

from app.config import settings
from app.services import analytics

MAX_TOOL_ROUNDS = 6
MAX_HISTORY_MESSAGES = 20
SESSION_TTL_SECONDS = 60 * 60 * 4  # 4 hours of inactivity

TOOLS_SPEC = [
    {
        "type": "function",
        "function": {
            "name": "query_deals",
            "description": "List/filter individual deals from the monday.com Deals board.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sector": {"type": "string", "description": "Exact sector name, e.g. 'Mining', 'Powerline', 'Renewables'."},
                    "stage": {"type": "string", "description": "Deal stage, e.g. 'H. Work Order Received'."},
                    "status": {"type": "string", "description": "Deal status: Open, Won, Dead, On Hold."},
                    "owner_code": {"type": "string", "description": "Deal owner code, e.g. 'OWNER_003'."},
                    "created_after": {"type": "string", "description": "ISO date YYYY-MM-DD, inclusive lower bound on Created Date."},
                    "created_before": {"type": "string", "description": "ISO date YYYY-MM-DD, inclusive upper bound on Created Date."},
                    "min_value": {"type": "number", "description": "Minimum deal value to include."},
                    "limit": {"type": "integer", "description": "Max rows to return, default 50."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pipeline_summary",
            "description": "Aggregate deal pipeline value/count grouped by sector, stage, owner_code, closure_probability, or status. Defaults to Open deals only.",
            "parameters": {
                "type": "object",
                "properties": {
                    "group_by": {"type": "string", "enum": ["sector", "stage", "owner_code", "closure_probability", "status"]},
                    "sector": {"type": "string"},
                    "status": {"type": "string", "description": "Filter to a specific status instead of the Open default."},
                    "created_after": {"type": "string"},
                    "created_before": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_work_orders",
            "description": "List/filter individual work orders from the monday.com Work Orders board.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sector": {"type": "string"},
                    "execution_status": {"type": "string"},
                    "invoice_status": {"type": "string"},
                    "customer_code": {"type": "string"},
                    "limit": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "revenue_summary",
            "description": "Contract value, billed value, collected value, and outstanding receivables from the Work Orders board, optionally filtered by sector.",
            "parameters": {
                "type": "object",
                "properties": {"sector": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sector_performance",
            "description": "Per-sector combined view: open/won pipeline (Deals) vs. contract/billed/collected/receivable (Work Orders).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delivery_risk_report",
            "description": "Work orders that look operationally at risk: overdue but not complete, or stuck billing.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "data_quality_overview",
            "description": "Row counts, dropped/blank rows, null field counts, and notes for both boards. Use when the user asks about data quality or completeness.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "leadership_update_brief",
            "description": "Pulls the combined pipeline + revenue + delivery-risk + data-quality numbers needed to draft a leadership/board update, optionally scoped to a date range or sector.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date_from": {"type": "string", "description": "ISO date, filters deals by Created Date."},
                    "date_to": {"type": "string"},
                    "sector": {"type": "string"},
                },
            },
        },
    },
]

TOOL_IMPL = {
    "query_deals": analytics.query_deals,
    "pipeline_summary": analytics.pipeline_summary,
    "query_work_orders": analytics.query_work_orders,
    "revenue_summary": analytics.revenue_summary,
    "sector_performance": analytics.sector_performance,
    "delivery_risk_report": analytics.delivery_risk_report,
    "data_quality_overview": analytics.data_quality_overview,
    "leadership_update_brief": analytics.leadership_update_brief,
}


def _system_prompt() -> str:
    today = time.strftime("%Y-%m-%d")
    return f"""You are the Skylark Drones Business Intelligence agent, built for founders and executives.

Today's date is {today}.

You answer questions using two live monday.com boards, reached only through the tools provided:
  - Deals: sales pipeline (stage, status, sector, owner, value, dates)
  - Work Orders: project execution + billing (status, sector, contract/billed/collected/receivable amounts, dates)

Hard rules:
1. Never invent numbers. Every figure in your answer must come from a tool call you actually made in this
   turn or a prior turn of this conversation. If you don't have a number, call a tool to get it, or say
   you don't have it.
2. Deal/work-order monetary values in these boards are labelled "Masked" -- they are real relative figures
   for analysis but have been deliberately obfuscated for confidentiality. Don't claim they are exact
   real-world currency figures; treat and present them as relative business metrics.
3. When a question is genuinely ambiguous (e.g. "this quarter" without saying which year, "the pipeline"
   without a sector, a term you can't map to a real status/sector/stage in the data), ask ONE brief
   clarifying question before calling tools -- don't guess silently. If you can make a reasonable default
   assumption and say so in one line, prefer that over blocking the user, unless the ambiguity is large.
4. Always surface data-quality caveats relevant to the answer (missing values, dropped rows, null counts)
   in a short "Note:" line when they materially affect the number you're giving -- don't bury this, but
   don't belabor it either.
5. Be concise and founder-friendly: lead with the answer/insight, then 2-4 supporting points, not raw
   tables. Use rupee-style numbers with commas for readability. Offer a one-line "so what" / implication
   when it's genuinely useful, not as filler.
6. For "prepare this for a leadership update" style requests: call leadership_update_brief (and other
   tools as needed for extra detail requested), then write a short, board-ready summary: pipeline health,
   revenue/collections, delivery risks, and a "data caveats" line -- structured with short headers, not a
   wall of text.
7. Query across both boards when the question calls for it (e.g. sector performance = pipeline + delivery
   + revenue together).
"""


class SessionStore:
    def __init__(self):
        self._sessions: dict[str, tuple[float, list[dict]]] = {}

    def get(self, session_id: str) -> list[dict]:
        self._evict_stale()
        entry = self._sessions.get(session_id)
        if entry:
            return entry[1]
        return []

    def set(self, session_id: str, messages: list[dict]):
        self._sessions[session_id] = (time.time(), messages)

    def _evict_stale(self):
        now = time.time()
        stale = [k for k, (ts, _) in self._sessions.items() if now - ts > SESSION_TTL_SECONDS]
        for k in stale:
            del self._sessions[k]


sessions = SessionStore()


def _client() -> OpenAI:
    if not settings.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is not set. Add it to your environment (see .env.example).")
    return OpenAI(api_key=settings.GROQ_API_KEY, base_url=settings.GROQ_BASE_URL)


def _run_tool(name: str, args: dict) -> dict:
    fn = TOOL_IMPL.get(name)
    if not fn:
        return {"error": f"Unknown tool '{name}'"}
    try:
        return fn(**args)
    except Exception as exc:  # noqa: BLE001 -- surfaced to the model, not the user, as a tool error
        return {"error": f"{type(exc).__name__}: {exc}"}


def chat(session_id: str, user_message: str) -> dict:
    """
    Runs one user turn through the tool-calling loop and returns
    {"reply": str, "tool_calls": [...]} -- tool_calls is included for
    transparency/debugging in the UI, not required to render the reply.
    """
    history = sessions.get(session_id)
    messages = [{"role": "system", "content": _system_prompt()}] + history + [
        {"role": "user", "content": user_message}
    ]

    client = _client()
    tool_call_log = []

    for _ in range(MAX_TOOL_ROUNDS):
        completion = client.chat.completions.create(
            model=settings.GROQ_MODEL,
            messages=messages,
            tools=TOOLS_SPEC,
            tool_choice="auto",
            temperature=0.2,
        )
        choice = completion.choices[0]
        msg = choice.message

        if not msg.tool_calls:
            reply = msg.content or "I don't have a response for that."
            new_history = (history + [
                {"role": "user", "content": user_message},
                {"role": "assistant", "content": reply},
            ])[-MAX_HISTORY_MESSAGES:]
            sessions.set(session_id, new_history)
            return {"reply": reply, "tool_calls": tool_call_log}

        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [
                {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in msg.tool_calls
            ],
        })

        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = _run_tool(tc.function.name, args)
            tool_call_log.append({"name": tc.function.name, "args": args})
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result, default=str),
            })

    # Ran out of tool rounds -- ask the model for a final answer with no more tools.
    completion = client.chat.completions.create(
        model=settings.GROQ_MODEL,
        messages=messages,
        temperature=0.2,
    )
    reply = completion.choices[0].message.content or "I wasn't able to finish that analysis -- could you narrow the question?"
    new_history = (history + [
        {"role": "user", "content": user_message},
        {"role": "assistant", "content": reply},
    ])[-MAX_HISTORY_MESSAGES:]
    sessions.set(session_id, new_history)
    return {"reply": reply, "tool_calls": tool_call_log}

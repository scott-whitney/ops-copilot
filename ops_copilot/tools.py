"""Tool schemas, pydantic input validation, and the dispatch router.

Four tools: three reads (query_tickets, get_ticket, aggregate_tickets) and one
mutation (update_ticket). The mutation never writes — it routes through the
confirmation gate (confirm.propose) and returns a pending-confirmation preview.

Design rule (state this in the README): tools do what the model can't reliably
do — fetch data and compute deterministically. Summaries and drafted messages
are left to the model's own text output, never a tool.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError

from . import confirm, db

# ---------------------------------------------------------------------------
# Tool schemas (Anthropic format; input_schema is JSON Schema)
# ---------------------------------------------------------------------------
TOOLS: list[dict[str, Any]] = [
    {
        "name": "query_tickets",
        "description": (
            "Fetch tickets matching optional filters. Use this to look up or "
            "list tickets before answering. Returns up to `limit` rows."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["open", "in_progress", "stuck", "done"],
                },
                "assignee": {
                    "type": "string",
                    "description": "Exact assignee name, or 'unassigned'.",
                },
                "priority": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "urgent"],
                },
                "min_age_days": {
                    "type": "integer",
                    "description": "Only tickets not updated in at least this many days.",
                },
                "limit": {"type": "integer", "default": 25},
            },
        },
    },
    {
        "name": "get_ticket",
        "description": "Fetch the full detail of a single ticket by id.",
        "input_schema": {
            "type": "object",
            "properties": {"ticket_id": {"type": "integer"}},
            "required": ["ticket_id"],
        },
    },
    {
        "name": "aggregate_tickets",
        "description": (
            "Compute deterministic counts/stats grouped by status, assignee, or "
            "priority. Use this for any 'how many' question — never count "
            "tickets yourself."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "group_by": {
                    "type": "string",
                    "enum": ["status", "assignee", "priority"],
                },
                "status": {
                    "type": "string",
                    "enum": ["open", "in_progress", "stuck", "done"],
                },
                "min_age_days": {"type": "integer"},
            },
            "required": ["group_by"],
        },
    },
    {
        "name": "update_ticket",
        "description": (
            "Propose a change to a ticket. This does NOT apply the change — it "
            "returns a preview that the human must confirm before it is "
            "committed. After calling this, tell the operator what you intend "
            "to change and ask them to confirm."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "integer"},
                "fields": {
                    "type": "object",
                    "description": (
                        'Fields to change, e.g. {"status": "in_progress", '
                        '"assignee": "Dana"}. Allowed: title, status, assignee, '
                        "priority, notes."
                    ),
                },
            },
            "required": ["ticket_id", "fields"],
        },
    },
]


# ---------------------------------------------------------------------------
# Input validation models
# ---------------------------------------------------------------------------
class QueryTicketsInput(BaseModel):
    status: Optional[str] = None
    assignee: Optional[str] = None
    priority: Optional[str] = None
    min_age_days: Optional[int] = None
    limit: int = Field(default=25, ge=1, le=200)


class GetTicketInput(BaseModel):
    ticket_id: int


class AggregateTicketsInput(BaseModel):
    group_by: str
    status: Optional[str] = None
    min_age_days: Optional[int] = None


class UpdateTicketInput(BaseModel):
    ticket_id: int
    fields: dict[str, Any]


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------
def _run_query_tickets(args: QueryTicketsInput) -> Any:
    return db.query_tickets(
        status=args.status,
        assignee=args.assignee,
        priority=args.priority,
        min_age_days=args.min_age_days,
        limit=args.limit,
    )


def _run_get_ticket(args: GetTicketInput) -> Any:
    ticket = db.get_ticket(args.ticket_id)
    if ticket is None:
        return {"error": f"No ticket with id {args.ticket_id}"}
    return ticket


def _run_aggregate_tickets(args: AggregateTicketsInput) -> Any:
    return db.aggregate_tickets(
        group_by=args.group_by,
        status=args.status,
        min_age_days=args.min_age_days,
    )


def _run_update_ticket(args: UpdateTicketInput) -> Any:
    # Never writes — stages a pending change and returns a preview + token.
    # The human approves later via confirm.commit(), called by the CLI directly.
    pending = confirm.propose(args.ticket_id, args.fields)
    return {
        "status": "pending_confirmation",
        "token": pending["token"],
        "ticket_id": pending["ticket_id"],
        "ticket_title": pending["ticket_title"],
        "preview": pending["preview"],
        "note": "Not applied. A human must confirm this change before it is written.",
    }


# name -> (pydantic model, implementation)
_DISPATCH = {
    "query_tickets": (QueryTicketsInput, _run_query_tickets),
    "get_ticket": (GetTicketInput, _run_get_ticket),
    "aggregate_tickets": (AggregateTicketsInput, _run_aggregate_tickets),
    "update_ticket": (UpdateTicketInput, _run_update_ticket),
}


def dispatch(name: str, tool_input: dict[str, Any]) -> Any:
    """Validate input, run the implementation, and return a JSON-able result.

    Errors are returned as `{"error": ...}` (not raised) so the agent loop can
    feed them back to the model as a tool_result and let it recover.
    """
    entry = _DISPATCH.get(name)
    if entry is None:
        return {"error": f"Unknown tool: {name}"}
    model, impl = entry
    try:
        args = model(**tool_input)
    except ValidationError as e:
        return {"error": "Invalid tool input", "details": e.errors()}
    try:
        return impl(args)
    except Exception as e:  # surface deterministic failures back to the model
        return {"error": str(e)}

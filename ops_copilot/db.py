"""SQLite read/write helpers for the tickets store.

Read helpers back the read tools (`query_tickets`, `get_ticket`,
`aggregate_tickets`). The single write helper (`apply_update`) is intentionally
NOT wired to a tool — it is called only by the confirmation gate's `commit()`,
so the model can never write directly.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "tickets.db"

VALID_STATUS = {"open", "in_progress", "stuck", "done"}
VALID_PRIORITY = {"low", "medium", "high", "urgent"}
# Fields a write is allowed to touch. id/created_at are never user-editable.
UPDATABLE_FIELDS = {"title", "status", "assignee", "priority", "notes"}


def _connect() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise FileNotFoundError(
            f"{DB_PATH} not found. Seed it first: python data/seed.py"
        )
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    # Surface unassigned as a readable value rather than null.
    if d.get("assignee") is None:
        d["assignee"] = "unassigned"
    return d


def _cutoff_date(min_age_days: int) -> str:
    """ISO date on/ before which a ticket counts as 'older than min_age_days'."""
    return (date.today() - timedelta(days=min_age_days)).isoformat()


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
def query_tickets(
    status: Optional[str] = None,
    assignee: Optional[str] = None,
    priority: Optional[str] = None,
    min_age_days: Optional[int] = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Return tickets matching the given filters (all optional)."""
    where: list[str] = []
    params: list[Any] = []

    if status is not None:
        where.append("status = ?")
        params.append(status)
    if assignee is not None:
        if assignee.lower() == "unassigned":
            where.append("assignee IS NULL")
        else:
            where.append("assignee = ?")
            params.append(assignee)
    if priority is not None:
        where.append("priority = ?")
        params.append(priority)
    if min_age_days is not None:
        where.append("updated_at <= ?")
        params.append(_cutoff_date(min_age_days))

    sql = "SELECT * FROM tickets"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at ASC LIMIT ?"
    params.append(int(limit))

    conn = _connect()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [_row_to_dict(r) for r in rows]


def get_ticket(ticket_id: int) -> Optional[dict[str, Any]]:
    """Return one ticket by id, or None if it doesn't exist."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
        ).fetchone()
    finally:
        conn.close()
    return _row_to_dict(row) if row is not None else None


def aggregate_tickets(
    group_by: str,
    status: Optional[str] = None,
    min_age_days: Optional[int] = None,
) -> dict[str, Any]:
    """Deterministic counts grouped by one of status / assignee / priority.

    Optionally pre-filtered by status and/or min_age_days. Returns the per-group
    counts plus a total — the model should never count rows itself.
    """
    if group_by not in {"status", "assignee", "priority"}:
        raise ValueError(f"group_by must be status|assignee|priority, got {group_by!r}")

    where: list[str] = []
    params: list[Any] = []
    if status is not None:
        where.append("status = ?")
        params.append(status)
    if min_age_days is not None:
        where.append("updated_at <= ?")
        params.append(_cutoff_date(min_age_days))

    # group_by is validated against a fixed allowlist above, safe to interpolate.
    col = "COALESCE(assignee, 'unassigned')" if group_by == "assignee" else group_by
    sql = f"SELECT {col} AS grp, COUNT(*) AS n FROM tickets"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " GROUP BY grp ORDER BY n DESC"

    conn = _connect()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    counts = {str(r["grp"]): r["n"] for r in rows}
    return {
        "group_by": group_by,
        "filters": {"status": status, "min_age_days": min_age_days},
        "counts": counts,
        "total": sum(counts.values()),
    }


# ---------------------------------------------------------------------------
# Write (gate-only — never exposed as a tool)
# ---------------------------------------------------------------------------
def validate_update(fields: dict[str, Any]) -> None:
    """Raise ValueError if `fields` is not a legal update. No DB access.

    Used by the confirmation gate (at propose time) and by apply_update (at
    commit time) — defense in depth, so an invalid change can never be stored
    or written.
    """
    if not fields:
        raise ValueError("No fields to update.")
    bad = set(fields) - UPDATABLE_FIELDS
    if bad:
        raise ValueError(f"Cannot update field(s): {sorted(bad)}")
    if "status" in fields and fields["status"] not in VALID_STATUS:
        raise ValueError(f"Invalid status: {fields['status']!r}")
    if "priority" in fields and fields["priority"] not in VALID_PRIORITY:
        raise ValueError(f"Invalid priority: {fields['priority']!r}")


def apply_update(ticket_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    """Apply a validated field update and return the new row.

    Called only by confirm.commit() after a human approves. Raises on unknown
    fields, bad enum values, or a missing ticket.
    """
    validate_update(fields)

    set_fields = dict(fields)
    set_fields["updated_at"] = date.today().isoformat()
    assignments = ", ".join(f"{k} = ?" for k in set_fields)
    params = list(set_fields.values()) + [ticket_id]

    conn = _connect()
    try:
        cur = conn.execute(
            f"UPDATE tickets SET {assignments} WHERE id = ?", params
        )
        if cur.rowcount == 0:
            conn.rollback()
            raise ValueError(f"No ticket with id {ticket_id}")
        conn.commit()
        row = conn.execute(
            "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
        ).fetchone()
    finally:
        conn.close()
    return _row_to_dict(row)

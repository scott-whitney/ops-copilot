"""The confirmation gate — the boundary between model intent and human authority.

`update_ticket` (the tool) never writes. It calls `propose()`, which validates
the change, builds a before/after preview, stores it as a *pending* change under
a short token, and returns that token to the model. The model then tells the
operator what it intends to do.

The write happens only when a human approves: the CLI/UI calls `commit(token)`
**directly** — not through the model. Intent comes from the model; authority
stays with the human.

State is in-process (a module-level dict), which is the right scope for a
single CLI session. Productionizing this means a real store keyed per user/
session — noted in the README's "how I'd productionize" section.
"""

from __future__ import annotations

import secrets
from typing import Any, Optional

from . import db

# token -> pending change record
_PENDING: dict[str, dict[str, Any]] = {}


def _new_token() -> str:
    # Short, human-readable, collision-resistant enough for a session.
    return secrets.token_hex(3)  # 6 hex chars, e.g. "a1b2c3"


def propose(ticket_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    """Validate a proposed change and stage it. Does NOT write.

    Returns a record with a `token`, the `ticket` summary, and a field-by-field
    `preview` of current vs. proposed values. Raises ValueError if the ticket
    doesn't exist or the change is illegal.
    """
    current = db.get_ticket(ticket_id)
    if current is None:
        raise ValueError(f"No ticket with id {ticket_id}")

    db.validate_update(fields)  # raises on unknown field / bad enum / empty

    preview = {
        field: {"current": current.get(field), "proposed": value}
        for field, value in fields.items()
    }
    token = _new_token()
    _PENDING[token] = {
        "token": token,
        "ticket_id": ticket_id,
        "ticket_title": current["title"],
        "fields": fields,
        "preview": preview,
    }
    return _PENDING[token]


def get_pending(token: str) -> Optional[dict[str, Any]]:
    return _PENDING.get(token)


def list_pending() -> list[dict[str, Any]]:
    return list(_PENDING.values())


def commit(token: str) -> dict[str, Any]:
    """Apply a staged change. THE ONLY PATH TO A WRITE.

    Called directly by the CLI/UI after a human approves — never by the model.
    Returns the updated ticket row. Raises KeyError on an unknown/expired token.
    """
    pending = _PENDING.pop(token, None)
    if pending is None:
        raise KeyError(f"No pending change with token {token!r}")
    return db.apply_update(pending["ticket_id"], pending["fields"])


def cancel(token: str) -> bool:
    """Discard a staged change without applying it. Returns True if one existed."""
    return _PENDING.pop(token, None) is not None


def clear() -> None:
    """Drop all staged changes (e.g. on CLI 'reset')."""
    _PENDING.clear()

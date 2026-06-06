"""FastAPI wrapper around the agent — a one-page web UI.

Same agent loop, same four tools, same confirmation gate as the CLI. The gate is
honored over HTTP exactly as in the terminal: POST /api/chat may return staged
changes, and nothing is written until POST /api/confirm arrives with the human's
approval. The browser is just another front-end calling commit() — authority
still lives with the human, not the model.

Run:  python -m ops_copilot.web      (serves http://127.0.0.1:8000)
State is a single in-process session — right for a local demo; productionizing
means per-user sessions (see the README).
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import confirm
from .agent import run_turn

load_dotenv()

app = FastAPI(title="Ops Copilot")
_STATIC = Path(__file__).resolve().parent / "static"

# Single in-memory conversation. Fine for a local demo; not multi-user.
_SESSION: dict[str, list] = {"history": []}


class ChatIn(BaseModel):
    message: str


class ConfirmIn(BaseModel):
    token: str
    approve: bool


def _pending_payload() -> list[dict]:
    return [
        {
            "token": p["token"],
            "ticket_id": p["ticket_id"],
            "ticket_title": p["ticket_title"],
            "preview": p["preview"],
        }
        for p in confirm.list_pending()
    ]


@app.get("/")
def index() -> FileResponse:
    return FileResponse(_STATIC / "index.html")


@app.post("/api/chat")
def chat(body: ChatIn):
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return JSONResponse(
            {"error": "ANTHROPIC_API_KEY is not set on the server."}, status_code=500
        )
    tools_used: list[str] = []
    try:
        answer, history = run_turn(
            body.message,
            _SESSION["history"],
            on_tool=lambda name, _i, _r: tools_used.append(name),
        )
    except Exception as e:  # surface API/runtime errors to the UI
        return JSONResponse({"error": str(e)}, status_code=500)

    _SESSION["history"] = history
    return {"answer": answer, "tools": tools_used, "pending": _pending_payload()}


@app.post("/api/confirm")
def confirm_change(body: ConfirmIn):
    """The write path — reached only by an explicit human approval from the UI."""
    if body.approve:
        try:
            row = confirm.commit(body.token)  # <- the ONLY DB write
        except KeyError as e:
            return JSONResponse({"error": str(e)}, status_code=404)
        return {"committed": True, "ticket": row}
    confirm.cancel(body.token)
    return {"committed": False}


@app.post("/api/reset")
def reset():
    _SESSION["history"] = []
    confirm.clear()
    return {"ok": True}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()

"""Interactive CLI for Ops Copilot.

Run:  python -m ops_copilot.cli

A simple REPL: type a question, see the answer. Tool calls are traced inline
(dimmed) so you can watch the agent reach for data. Type 'exit' or Ctrl-D to
quit, 'reset' to clear the conversation history.
"""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv

from . import confirm
from .agent import run_turn

BANNER = """\
Ops Copilot (read-only milestone)
Ask things like:
  - How many tickets are stuck?
  - Show me everything urgent and unassigned
  - Which tickets have been stuck for more than 3 days?
  - Who has the most open tickets?
Type 'reset' to clear history, 'exit' to quit.
"""


def _resolve_pending() -> None:
    """Ask the human to approve each staged change, then commit it directly.

    This is the authority boundary: the model proposed via update_ticket, but
    the write only happens here, on an explicit human 'yes' — and commit() is
    called by the CLI, never by the model.
    """
    for change in confirm.list_pending():
        token = change["token"]
        print(
            f"\033[93m  pending change to ticket #{change['ticket_id']} "
            f"({change['ticket_title']}):\033[0m"
        )
        for field, vals in change["preview"].items():
            print(f"    {field}: {vals['current']!r}  ->  {vals['proposed']!r}")
        try:
            ans = input("  Apply this change? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = "n"
            print()

        if ans in {"y", "yes"}:
            try:
                row = confirm.commit(token)  # <- the ONLY write path
                print(f"\033[92m  ✓ committed. status={row['status']} "
                      f"assignee={row['assignee']}\033[0m")
            except Exception as e:
                print(f"\033[91m  ✗ commit failed: {e}\033[0m")
        else:
            confirm.cancel(token)
            print("\033[90m  ✗ discarded (no change written)\033[0m")


def _trace_tool(name: str, tool_input: dict, result) -> None:
    if isinstance(result, list):
        summary = f"{len(result)} row(s)"
    elif isinstance(result, dict) and "error" in result:
        summary = f"error: {result['error']}"
    else:
        summary = "ok"
    # Dim grey trace line.
    print(f"\033[90m  → {name}({tool_input}) → {summary}\033[0m")


def main() -> int:
    # Windows consoles default to cp1252, which crashes on emoji/unicode the
    # model may emit. Force UTF-8 so any answer prints cleanly.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    load_dotenv()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add "
            "your key.",
            file=sys.stderr,
        )
        return 1

    print(BANNER)
    history: list[dict] = []

    while True:
        try:
            user = input("\033[1myou>\033[0m ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if not user:
            continue
        if user.lower() in {"exit", "quit"}:
            return 0
        if user.lower() == "reset":
            history = []
            confirm.clear()
            print("(history cleared)")
            continue

        try:
            answer, history = run_turn(user, history, on_tool=_trace_tool)
        except Exception as e:  # keep the REPL alive on API/runtime errors
            print(f"\033[91merror:\033[0m {e}")
            continue

        print(f"\n{answer}\n")
        # If the model staged a write this turn, the human approves it now.
        _resolve_pending()


if __name__ == "__main__":
    raise SystemExit(main())

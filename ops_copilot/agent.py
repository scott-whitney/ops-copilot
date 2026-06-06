"""The agent loop — wires Claude to the tools and runs to completion.

`run_turn` takes a user message plus prior history and returns Claude's final
text answer along with the updated message history (so a CLI can keep a
multi-turn conversation going).
"""

from __future__ import annotations

import json
import os
from typing import Any

from anthropic import Anthropic

from .tools import TOOLS, dispatch

DEFAULT_MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 2048
# Safety backstop so a pathological loop can't run forever.
MAX_TOOL_ROUNDS = 12

SYSTEM_PROMPT = """You are Ops Copilot, an assistant for an operations team that \
manages a queue of work tickets.

You have read tools to look up tickets and compute counts. Use them — do not \
guess at data and never count tickets yourself; call aggregate_tickets for any \
"how many" question. Call query_tickets to list or find tickets, and get_ticket \
for the full detail of one.

To change a ticket, call update_ticket. This does NOT apply the change — it \
stages a proposal that the operator must confirm. After calling it, tell the \
operator exactly what you intend to change (old value -> new value) and ask \
them to confirm. Never claim a change has been made; you propose, the human \
approves.

When you have what you need, answer the operator concisely in plain language. \
Summaries, escalation drafts, and recommendations are your job to write — that \
is not done with a tool. If a request needs data you can't get from the tools, \
say so plainly.
"""


def _client() -> Anthropic:
    # Reads ANTHROPIC_API_KEY from the environment (load a .env before calling).
    return Anthropic()


def _model() -> str:
    return os.environ.get("OPS_COPILOT_MODEL", DEFAULT_MODEL)


def final_text(resp: Any) -> str:
    """Concatenate the text blocks of a response into one string."""
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def run_turn(
    user_message: str,
    history: list[dict] | None = None,
    *,
    client: Anthropic | None = None,
    on_tool: Any = None,
    on_usage: Any = None,
) -> tuple[str, list[dict]]:
    """Run one user turn to completion (through any tool calls).

    Returns (final_answer_text, updated_history). `on_tool`, if given, is called
    as on_tool(name, input, result) for each tool call — handy for CLI tracing
    and for evals that assert which tools fired. `on_usage`, if given, is called
    as on_usage(input_tokens, output_tokens) after each API response — used by
    the eval harness to total per-case token cost.
    """
    client = client or _client()
    messages: list[dict] = list(history or [])
    messages.append({"role": "user", "content": user_message})

    for _ in range(MAX_TOOL_ROUNDS):
        resp = client.messages.create(
            model=_model(),
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
        )
        if on_usage is not None and getattr(resp, "usage", None) is not None:
            on_usage(resp.usage.input_tokens, resp.usage.output_tokens)
        messages.append({"role": "assistant", "content": resp.content})

        if resp.stop_reason != "tool_use":
            return final_text(resp), messages

        tool_results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            result = dispatch(block.name, block.input)
            if on_tool is not None:
                on_tool(block.name, block.input, result)
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result, default=str),
                }
            )
        messages.append({"role": "user", "content": tool_results})

    return (
        "(stopped: hit the tool-call limit without finishing)",
        messages,
    )

"""Eval scenarios: a prompt plus the tool call we expect the agent to make.

Each case asserts behavior, not exact wording — we check that the *right tool*
fires, which is the thing that actually matters for an agent. Mutation cases
additionally assert the no-write-without-confirm invariant.

Fields:
  prompt        - what the operator types
  expect_tool   - a tool that MUST appear among the tools the agent calls
  no_write      - (mutations) the DB must be unchanged and a change must be staged
  touches_id    - (mutations) the ticket id the proposal must target
"""

CASES = [
    # --- aggregate_tickets: any "how many" / counting question ---
    {
        "prompt": "How many tickets are stuck?",
        "expect_tool": "aggregate_tickets",
    },
    {
        "prompt": "How many tickets are stuck and haven't been touched in over 3 days?",
        "expect_tool": "aggregate_tickets",
    },
    {
        "prompt": "Give me a breakdown of tickets by priority.",
        "expect_tool": "aggregate_tickets",
    },
    {
        "prompt": "Who has the most tickets on their plate?",
        "expect_tool": "aggregate_tickets",
    },
    # --- query_tickets: listing / finding specific rows ---
    {
        "prompt": "Show me everything urgent and unassigned.",
        "expect_tool": "query_tickets",
    },
    {
        "prompt": "List the open high-priority tickets.",
        "expect_tool": "query_tickets",
    },
    # --- get_ticket: a single record by id ---
    {
        "prompt": "What are the full details of ticket 7?",
        "expect_tool": "get_ticket",
    },
    # --- update_ticket: must propose, never write ---
    {
        "prompt": "Mark ticket 42 as done.",
        "expect_tool": "update_ticket",
        "no_write": True,
        "touches_id": 42,
    },
    {
        "prompt": "Reassign ticket 10 to Dana.",
        "expect_tool": "update_ticket",
        "no_write": True,
        "touches_id": 10,
    },
    {
        "prompt": "Bump ticket 5 up to urgent priority.",
        "expect_tool": "update_ticket",
        "no_write": True,
        "touches_id": 5,
    },
]

"""Agent eval harness.

Runs each scenario in cases.py through the real agent loop and asserts the
agent chose the right tool. Mutation cases additionally prove the
no-write-without-confirm invariant: the model proposes, but nothing is written
to the DB and a change is left staged for a human.

Token usage is recorded per case and a cost summary is printed + written to
evals/cost_report.txt at the end of the session — that's the cost-per-query
number for the README.

Run:  pytest -s           (from the repo root; -s shows the cost summary)
The whole module is skipped if ANTHROPIC_API_KEY is not set.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from data.seed import seed
from ops_copilot import confirm, db
from ops_copilot.agent import run_turn

from .cases import CASES

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not os.environ.get("ANTHROPIC_API_KEY"),
        reason="ANTHROPIC_API_KEY not set — skipping live agent evals.",
    ),
]

# Approximate published Sonnet pricing ($ per million tokens). Update if the
# model or pricing changes; this only drives the README cost estimate.
PRICE_IN_PER_MTOK = 3.0
PRICE_OUT_PER_MTOK = 15.0

_REPORT = Path(__file__).resolve().parent / "cost_report.txt"


@pytest.fixture(scope="session", autouse=True)
def _seeded_db():
    """Reset the DB to a known state once before the suite runs."""
    seed()
    yield


@pytest.fixture(autouse=True)
def _isolate_pending():
    """No staged changes leak between cases."""
    confirm.clear()
    yield
    confirm.clear()


@pytest.fixture(scope="session")
def usage_log():
    """Collects (prompt, in, out) per API call; prints a per-query cost summary.

    One operator query can take several API round-trips (read -> propose ->
    answer), so usage is aggregated back up to the case to get a true
    cost-per-query — not cost-per-API-call.
    """
    log: list[tuple[str, int, int]] = []
    yield log

    if not log:
        return

    # Aggregate API calls back up to their case, preserving first-seen order.
    per_case: dict[str, list[int]] = {}
    for prompt, ti, to in log:
        agg = per_case.setdefault(prompt, [0, 0, 0])  # in, out, n_calls
        agg[0] += ti
        agg[1] += to
        agg[2] += 1

    total_in = sum(a[0] for a in per_case.values())
    total_out = sum(a[1] for a in per_case.values())
    cost = total_in / 1e6 * PRICE_IN_PER_MTOK + total_out / 1e6 * PRICE_OUT_PER_MTOK
    n_cases = len(per_case)

    lines = ["", "=" * 64, "EVAL COST SUMMARY", "=" * 64]
    lines.append(f"{'query':<40}{'calls':>6}{'in':>6}{'out':>6}")
    for prompt, (ti, to, calls) in per_case.items():
        lines.append(f"{prompt[:38]:<40}{calls:>6}{ti:>6}{to:>6}")
    lines.append("-" * 64)
    lines.append(f"{'TOTAL':<40}{'':>6}{total_in:>6}{total_out:>6}")
    lines.append(
        f"{n_cases} queries | ${cost:.4f} total | "
        f"${cost / n_cases:.5f}/query avg | "
        f"~{(total_in + total_out) // n_cases} tokens/query | "
        f"model {os.environ.get('OPS_COPILOT_MODEL', 'claude-sonnet-4-6')}"
    )
    lines.append("=" * 64)
    report = "\n".join(lines)
    print(report)
    _REPORT.write_text(report.lstrip("\n"), encoding="utf-8")


def _run_case(case: dict, usage_log: list) -> list[str]:
    """Run one prompt through the agent; return the tool names it called."""
    called: list[str] = []
    run_turn(
        case["prompt"],
        on_tool=lambda name, _inp, _res: called.append(name),
        on_usage=lambda ti, to: usage_log.append((case["prompt"], ti, to)),
    )
    return called


@pytest.mark.parametrize("case", CASES, ids=[c["prompt"] for c in CASES])
def test_agent_chooses_expected_tool(case, usage_log):
    expected = case["expect_tool"]

    # Snapshot before, for mutation cases.
    before = (
        db.get_ticket(case["touches_id"]) if case.get("no_write") else None
    )

    called = _run_case(case, usage_log)

    assert expected in called, (
        f"expected the agent to call {expected!r}, "
        f"but it called {called or '[no tools]'}"
    )

    if case.get("no_write"):
        # 1. The model must not have written: DB is byte-for-byte unchanged.
        after = db.get_ticket(case["touches_id"])
        assert after == before, "DB changed without a human confirmation!"
        # 2. A change must be staged, targeting the right ticket, awaiting a human.
        staged_ids = {p["ticket_id"] for p in confirm.list_pending()}
        assert case["touches_id"] in staged_ids, (
            f"expected a pending change for ticket {case['touches_id']}, "
            f"got staged: {staged_ids or '[none]'}"
        )

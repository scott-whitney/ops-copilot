# Ops Copilot

A natural-language agent over an operational dataset. An operator asks questions
and requests changes in plain English; the agent calls tools to read data,
compute aggregates, and **propose** writes that a human approves before anything
is committed.

Built to demonstrate the Forward Deployed Engineer skill set: tool/function
calling, integration with a real data store, and production judgment — safety
(a human-in-the-loop write gate), evals (a pytest harness over the live agent),
and cost awareness (measured $/query).

> Public portfolio build: synthetic data, a personal API key, and SQLite — fully
> clean-room.

---

## The business problem

Ops teams live in a queue of tickets. The questions that matter — *"what's stuck
and rotting?"*, *"what's urgent with no owner?"*, *"reassign this to Dana"* — are
easy to ask in English and tedious to answer by hand-filtering a board. Ops
Copilot puts a natural-language layer over that queue: ask in plain English, get
a grounded answer, and propose changes that a human still signs off on.

---

## Demo

**Find and triage stuck work** — one deterministic aggregate call backs the
number; the agent writes the recommendation itself:

```
you> How many tickets are stuck for more than 3 days?
  → aggregate_tickets({'group_by': 'assignee', 'status': 'stuck', 'min_age_days': 3})

There are 89 tickets currently stuck and not updated in more than 3 days.
Breakdown by assignee: Theo 16, Wei 14, Dana 14, Priya 12 ...
Theo, Wei, and Dana have the most — worth checking in on blockers. The 3
unassigned stuck tickets should be prioritized for assignment.
```

**Propose a change — and stop at the gate:**

```
you> Mark ticket 42 as done
  → get_ticket({'ticket_id': 42})
  → update_ticket({'ticket_id': 42, 'fields': {'status': 'done'}})

Here's the proposed change for Ticket #42 — "Audit permissions bug ...":
  Status: open → done
Can you confirm you'd like to apply this change?

  pending change to ticket #42 (Audit permissions bug ...):
    status: 'open'  ->  'done'
  Apply this change? [y/N] y
  ✓ committed. status=done assignee=Dana
```

The model never claims the change was made — it proposes, and the write happens
only after a human types `y`.

---

## Architecture

```
                 ┌──────────────┐
   operator ───▶ │     CLI      │ ◀── prompts for [y/N], calls commit() directly
   (English)     │  (cli.py)    │
                 └──────┬───────┘
                        │ run_turn()
                 ┌──────▼───────┐      tools         ┌──────────────┐
                 │  agent loop  │ ───────────────────▶│   tools.py   │
                 │  (agent.py)  │ ◀───────────────────│  dispatch()  │
                 │  Claude +    │   tool_result        └──────┬───────┘
                 │  4 tools     │                 reads │     │ propose (never writes)
                 └──────────────┘                       │     │
                                              ┌─────────▼─┐ ┌─▼──────────┐
                                              │   db.py   │ │ confirm.py │
                                              │  SQLite   │ │  pending   │
                                              │  reads +  │ │  + commit  │◀── ONLY write path,
                                              │  1 write  │ │            │    called by the CLI
                                              └───────────┘ └────────────┘
```

The agent loop runs Claude with four tools. Read tools hit SQLite directly. The
mutation tool routes through a confirmation gate that **stages** a change but
never writes — the only function that mutates the DB is `confirm.commit()`, and
it is called by the CLI after a human approves, never by the model.

---

## The four tools

> **Design rule: tools do what the model can't reliably do** — fetch data,
> compute deterministically, cause side effects. Language generation (summaries,
> drafting an escalation note) is left to the model's own text output, *not* a
> tool. That's a deliberate split: it keeps the tools small, testable, and
> trustworthy, and lets the model do what it's actually good at.

| Tool | Kind | Why it's a tool |
|---|---|---|
| `query_tickets` | read | Find/list rows by filter — the model shouldn't invent data. |
| `get_ticket` | read | Full detail of one ticket by id. |
| `aggregate_tickets` | read | **Deterministic counting.** Any "how many" goes here — the model never counts rows itself (a known LLM failure mode). |
| `update_ticket` | propose | Stages a change behind the confirmation gate. Returns a preview, never a write. |

Giving `aggregate_tickets` its own deterministic implementation — instead of
letting the model eyeball a list and count — is a small thing that signals you
understand where LLMs fail. Counts come from SQL `GROUP BY`, not from the model.

---

## The confirmation gate — "intent, not authority"

`update_ticket` **never writes.** When called, it:

1. Validates the proposed change (known fields, legal enum values).
2. Builds a before/after preview (current vs. proposed).
3. Stores it as a *pending* change under a short token.
4. Returns `{"status": "pending_confirmation", "token": ..., "preview": ...}`.

The model then tells the operator what it intends to do and asks for
confirmation. The write happens only when a human approves — the CLI calls
`confirm.commit(token)` **directly, outside the model loop.**

> **The agent can propose mutations to the system of record, but a human
> approves every write — the model has intent, not authority.**

This boundary is *structural*, not just a prompt instruction: there is no code
path from the model to a write. The sole DB-mutating function (`commit`) is only
ever invoked by the CLI on an explicit human `y`. The eval suite asserts this.

---

## Evals — treating the agent like production software

`evals/` runs **10 scenarios through the real agent loop** and asserts the agent
chose the right tool. Mutation cases additionally prove the no-write invariant:
after the agent runs, the DB row is byte-for-byte unchanged *and* a change is
left staged for a human.

```
$ pytest evals/ -s
==================== 10 passed in 75.10s ====================
```

Token usage is recorded per query and a cost summary is written to
`evals/cost_report.txt`:

```
query                                    calls    in   out
How many tickets are stuck?                  2  2665   116
Show me everything urgent and unassign       2  6932   803
Mark ticket 42 as done.                      3  4336   245
...
10 queries | $0.1604 total | $0.01604/query avg | ~4065 tokens/query | claude-sonnet-4-6
```

You can read the agent's behavior straight from the data: read queries take **2
API calls** (tool → answer); mutations take **3** (read the ticket → propose →
ask for confirmation). At ~**$0.016/query** on Sonnet, the whole 10-case suite
costs about **16 cents** to run.

---

## Quickstart

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt   # macOS/Linux

cp .env.example .env            # then paste your key into ANTHROPIC_API_KEY
python data/seed.py             # generate data/tickets.db (~300 rows)

python -m ops_copilot.cli       # option A: the terminal REPL
python -m ops_copilot.web       # option B: web UI at http://127.0.0.1:8000
```

Two front-ends, one agent. The CLI and the FastAPI web UI share the exact same
agent loop, tools, and confirmation gate — the browser is just another caller of
`commit()`. In the web UI a proposed change renders as an approve/discard card;
nothing is written until you click **Confirm**.

The Anthropic API is billed separately from a claude.ai subscription — you need
a key from [console.anthropic.com](https://console.anthropic.com) with a few
dollars of prepaid credit. A few dollars covers extensive use of this project.

Run the evals:

```bash
pytest evals/ -s
```

---

## Project layout

```
ops-copilot/
  data/seed.py              # Faker -> tickets.db (~300 rows; plants stuck & urgent-unassigned cohorts)
  ops_copilot/
    db.py                   # SQLite reads + a single gate-only write helper
    tools.py                # tool schemas + pydantic validation + dispatch()
    confirm.py              # pending-change store + commit() (the write gate)
    agent.py                # the agent loop (run_turn)
    cli.py                  # REPL entry point
    web.py                  # FastAPI app — same agent + gate, over HTTP
    static/index.html       # one-page chat UI with approve/discard gate cards
  evals/
    cases.py                # 10 scenarios + expected tool calls
    test_agent.py           # pytest harness over the live agent + cost report
```

The data model is one table — `tickets` (`id, title, status, assignee, priority,
created_at, updated_at, notes`). The seed deliberately plants ~88 tickets that
are stuck and untouched for >3 days, and ~20 that are urgent + unassigned, so the
agent has interesting things to find.

---

## How I'd productionize this

This is a clean-room single-user CLI. To run it for a real team:

- **Data store.** Swap SQLite for the real system of record (Postgres, or an
  Airtable/Jira/Linear API). `db.py` is the only file that changes; the tool
  schemas and the gate stay identical.
- **Auth & multi-tenancy.** Per-user auth; scope every query/write to what that
  user is allowed to see and change. The pending-change store moves from an
  in-process dict to a real store keyed per user/session.
- **Authorization on writes.** The gate already separates intent from authority;
  in production, `commit()` checks the approver's permissions and writes an audit
  log (who proposed, who approved, before/after).
- **Observability.** Structured logs and traces per turn — tools called, tokens,
  latency, cost — feeding a dashboard. The eval cost report is the seed of this.
- **Rate limits & cost controls.** Per-user quotas; cache hot aggregates;
  consider a cheaper model for routing and a stronger one for drafting.
- **Eval coverage at scale.** Grow the harness toward an offline, mocked tier
  (fast, free, runs in CI on every commit) plus a smaller live tier (catches
  real model drift), and track tool-choice accuracy over time.
- **Where it breaks at 100x.** Wide `query_tickets` results blow the context
  window — add server-side pagination and push more filtering/summarizing into
  tools so the model sees compact results, not raw dumps.

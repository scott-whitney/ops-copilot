"""Seed a synthetic `tickets.db` with Faker.

Generates ~300 tickets. Deliberately plants two interesting cohorts so the
agent has real things to find:
  - a chunk that has been "stuck" (status=stuck) and not updated in >3 days
  - a few that are urgent + unassigned

Run:  python -m data.seed       (from the repo root)
   or  python data/seed.py
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

from faker import Faker

DB_PATH = Path(__file__).resolve().parent / "tickets.db"

STATUSES = ["open", "in_progress", "stuck", "done"]
PRIORITIES = ["low", "medium", "high", "urgent"]

# A small, stable cast of assignees makes group-by results readable.
ASSIGNEES = ["Dana", "Priya", "Marcus", "Lena", "Omar", "Sofia", "Theo", "Wei"]

N_ROWS = 300
SEED = 1234  # deterministic data so evals and demos are reproducible

SCHEMA = """
CREATE TABLE tickets (
    id         INTEGER PRIMARY KEY,
    title      TEXT    NOT NULL,
    status     TEXT    NOT NULL,
    assignee   TEXT,                 -- NULL means unassigned
    priority   TEXT    NOT NULL,
    created_at TEXT    NOT NULL,     -- ISO date (YYYY-MM-DD)
    updated_at TEXT    NOT NULL,     -- ISO date (YYYY-MM-DD)
    notes      TEXT
);
"""


def _title(fake: Faker) -> str:
    verb = fake.random_element(
        ["Fix", "Investigate", "Roll out", "Migrate", "Audit", "Refresh", "Unblock"]
    )
    noun = fake.random_element(
        [
            "billing export",
            "onboarding flow",
            "data sync",
            "login latency",
            "dashboard widget",
            "webhook retries",
            "report pipeline",
            "permissions bug",
            "search index",
            "email digest",
        ]
    )
    return f"{verb} {noun} for {fake.company()}"


def build_rows(fake: Faker, today: date) -> list[dict]:
    rows: list[dict] = []

    for i in range(1, N_ROWS + 1):
        # First ~40 rows are the "stuck > 3 days" cohort.
        if i <= 40:
            status = "stuck"
            updated_days_ago = fake.random_int(4, 30)
            priority = fake.random_element(["medium", "high", "urgent"])
            assignee = fake.random_element(ASSIGNEES)
        # Next ~12 rows are urgent + unassigned (a queue that needs triage).
        elif i <= 52:
            status = fake.random_element(["open", "in_progress"])
            updated_days_ago = fake.random_int(0, 5)
            priority = "urgent"
            assignee = None
        else:
            status = fake.random_element(STATUSES)
            updated_days_ago = fake.random_int(0, 20)
            priority = fake.random_element(PRIORITIES)
            # ~1 in 8 of the remainder are also unassigned.
            assignee = None if fake.boolean(chance_of_getting_true=12) else fake.random_element(ASSIGNEES)

        updated = today - timedelta(days=updated_days_ago)
        created = updated - timedelta(days=fake.random_int(0, 45))

        rows.append(
            {
                "id": i,
                "title": _title(fake),
                "status": status,
                "assignee": assignee,
                "priority": priority,
                "created_at": created.isoformat(),
                "updated_at": updated.isoformat(),
                "notes": fake.sentence(nb_words=10),
            }
        )

    return rows


def seed(db_path: Path = DB_PATH) -> None:
    fake = Faker()
    Faker.seed(SEED)

    today = date.today()
    rows = build_rows(fake, today)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.executemany(
            """
            INSERT INTO tickets
                (id, title, status, assignee, priority, created_at, updated_at, notes)
            VALUES
                (:id, :title, :status, :assignee, :priority, :created_at, :updated_at, :notes)
            """,
            rows,
        )
        conn.commit()
    finally:
        conn.close()

    # Quick eyeball summary so you can sanity-check after seeding.
    stuck_old = sum(
        1
        for r in rows
        if r["status"] == "stuck"
        and (today - date.fromisoformat(r["updated_at"])).days > 3
    )
    urgent_unassigned = sum(
        1 for r in rows if r["priority"] == "urgent" and r["assignee"] is None
    )
    print(f"Seeded {len(rows)} tickets -> {db_path}")
    print(f"  stuck & not updated >3 days: {stuck_old}")
    print(f"  urgent & unassigned:         {urgent_unassigned}")


if __name__ == "__main__":
    seed()

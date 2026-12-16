"""Seed a dev database with many tasks and chat messages for scale checks (Item 12).

Usage (inside the backend container or a venv with deps):
    python scripts/seed_scale.py --tasks 5000 --messages 5000
    # then measure, for example:
    curl -o /dev/null -s -w '%{time_total}\\n' -H "Authorization: Bearer $TOKEN" \\
      'http://localhost:8000/api/v1/tasks?limit=50'

Refuses to run when NETCOMPLY_ENVIRONMENT is "production".
"""

from __future__ import annotations

import argparse
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, default=1000)
    parser.add_argument("--messages", type=int, default=1000)
    parser.add_argument(
        "--database-url",
        default=os.environ.get("NETCOMPLY_DATABASE_URL_SYNC", ""),
        help="PostgreSQL sync URL (default: NETCOMPLY_DATABASE_URL_SYNC).",
    )
    args = parser.parse_args()
    if os.environ.get("NETCOMPLY_ENVIRONMENT", "").lower() in {"production", "prod"}:
        print("Refusing to seed a production environment.")
        return 1
    if not args.database_url:
        print("Set NETCOMPLY_DATABASE_URL_SYNC or pass --database-url.")
        return 1

    engine = create_engine(args.database_url)
    started = time.perf_counter()
    now = datetime.now(UTC)
    with engine.begin() as conn:
        owner_id = conn.execute(text("SELECT id FROM users ORDER BY created_at LIMIT 1")).scalar()
        session_id = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO chat_sessions (id, owner_user_id, title, created_at, updated_at) "
                "VALUES (:id, :owner, 'Scale seed', :now, :now)"
            ),
            {"id": session_id, "owner": owner_id, "now": now},
        )
        if args.tasks:
            rows = [
                {
                    "id": uuid.uuid4(),
                    "status": "SUCCESS",
                    "created_at": now - timedelta(seconds=i),
                    "updated_at": now,
                }
                for i in range(args.tasks)
            ]
            conn.execute(
                text(
                    "INSERT INTO tasks (id, task_type, status, source, created_at, updated_at) "
                    "VALUES (:id, 'OBSERVE', :status, 'api', :created_at, :updated_at)"
                ),
                rows,
            )
        if args.messages:
            rows = [
                {
                    "id": uuid.uuid4(),
                    "session_id": session_id,
                    "role": "user",
                    "content": f"Scale message {i} token{i % 50}",
                    "created_at": now - timedelta(seconds=i),
                }
                for i in range(args.messages)
            ]
            conn.execute(
                text(
                    "INSERT INTO chat_messages (id, session_id, role, content, created_at) "
                    "VALUES (:id, :session_id, :role, :content, :created_at)"
                ),
                rows,
            )
    engine.dispose()
    elapsed = time.perf_counter() - started
    print(f"Seeded {args.tasks} tasks and {args.messages} messages in {elapsed:.2f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

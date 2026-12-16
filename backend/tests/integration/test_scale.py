"""Basic list and search scale check (Item 12).

Seeds a larger data set directly, then asserts list paging stays correct and
fast. Timing bounds are generous so the test is stable on slow CI runners;
run ``scripts/seed_scale.py`` against a dev database for real measurements.
"""

from __future__ import annotations

import time
import uuid

import pytest

pytestmark = pytest.mark.integration


async def test_task_list_pagination_and_chat_search_latency(client):
    from app.database.session import get_sessionmaker
    from app.models.chat import ChatMessage, ChatSession
    from app.models.tasks import Task

    me = (await client.get("/api/v1/auth/me")).json()
    token = f"scaletoken{uuid.uuid4().hex[:6]}"
    async with get_sessionmaker()() as session:
        session.add_all([Task(task_type="OBSERVE", status="SUCCESS") for _ in range(1500)])
        chat = ChatSession(owner_user_id=uuid.UUID(me["id"]), title="Scale seed")
        session.add(chat)
        await session.flush()
        session.add_all(
            [
                ChatMessage(
                    session_id=chat.id,
                    role="user",
                    content=f"Bulk message {i} {token}" if i % 100 == 0 else f"Bulk message {i}",
                )
                for i in range(800)
            ]
        )
        await session.commit()

    started = time.perf_counter()
    first = await client.get("/api/v1/tasks", params={"limit": 50, "offset": 0})
    first_elapsed = time.perf_counter() - started
    assert first.status_code == 200, first.text
    body = first.json()
    assert len(body["items"]) == 50
    assert body["page"]["total"] >= 1500
    assert first_elapsed < 3.0

    # The second page does not overlap the first.
    second = await client.get("/api/v1/tasks", params={"limit": 50, "offset": 50})
    assert second.status_code == 200
    first_ids = {t["id"] for t in body["items"]}
    second_ids = {t["id"] for t in second.json()["items"]}
    assert first_ids.isdisjoint(second_ids)

    started = time.perf_counter()
    search = await client.get("/api/v1/chat/search", params={"q": token})
    search_elapsed = time.perf_counter() - started
    assert search.status_code == 200, search.text
    assert len(search.json()["items"]) >= 1
    assert search_elapsed < 3.0

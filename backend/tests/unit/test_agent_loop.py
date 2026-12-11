"""Agent-loop recursion-bound tests (PRD AI-009).

The runner hook fires on every completed OBSERVE task, including the loop's
own follow-ups. Without the source guard, each follow-up completion spawns
another follow-up — unbounded task creation (observed live: 985 rounds in
seconds). These tests pin the boundary.
"""

from unittest.mock import MagicMock

import pytest

from app.ai.agent import run_followup_rounds


class _Scalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _Scalars(self._rows)


class _Session:
    """Returns canned rows for TaskTarget and TaskResult selects."""

    def __init__(self, target_rows, result_rows):
        self._targets = target_rows
        self._results = result_rows

    async def execute(self, stmt):
        from app.models.chat import TaskResult
        from app.models.tasks import TaskTarget

        entity = stmt.column_descriptions[0]["entity"]
        if entity is TaskTarget:
            return _Result(self._targets)
        if entity is TaskResult:
            return _Result(self._results)
        return _Result([])

    def add(self, obj):
        pass

    async def flush(self):
        return None

    async def commit(self):
        return None


def _task(source: str = "chat"):
    from app.core.enums import TaskStatus
    from app.models.tasks import Task

    return Task(
        task_type="OBSERVE",
        status=TaskStatus.SUCCESS.value,
        chat_session_id=__import__("uuid").uuid4(),
        original_prompt="Any CRC errors on SW-DEMO-01?",
        source=source,
    )


@pytest.mark.asyncio
async def test_agent_loop_task_never_spawns_followup(monkeypatch):
    """A completed agent_loop task must return zero rounds — no recursion."""
    target = MagicMock()
    target.device_id = __import__("uuid").uuid4()
    result = MagicMock()
    result.result_type = "interfaces"
    result.status = "SUCCESS"
    result.result_json = {}

    session = _Session([target], [result])
    task = _task(source="agent_loop")
    rounds = await run_followup_rounds(session, task, runner=MagicMock())
    assert rounds == []


@pytest.mark.asyncio
async def test_user_initiated_task_may_spawn_one_round(monkeypatch):
    """A chat-sourced task MAY spawn a round (the happy path is permitted;
    the AI service will raise/fallback in absence of a real provider, which
    also ends the loop — the key assertion is no exception escapes)."""
    import uuid as _uuid

    target = MagicMock()
    target.device_id = _uuid.uuid4()
    result = MagicMock()
    result.result_type = "interfaces"
    result.status = "SUCCESS"
    result.result_json = {}

    session = _Session([target], [result])
    task = _task(source="chat")

    async def _boom(*a, **k):
        raise RuntimeError("no provider configured in this test")

    monkeypatch.setattr("app.ai.agent.AIService.interpret", _boom)
    rounds = await run_followup_rounds(session, task, runner=MagicMock())
    # Interpretation failure ends the loop cleanly with zero rounds.
    assert rounds == []

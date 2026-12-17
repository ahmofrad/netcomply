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


class _MultiRoundSession:
    """In-memory session supporting multi-round inline follow-up tests."""

    def __init__(self, devices, target_rows, result_rows, user=None):
        self._devices = {d.id: d for d in devices}
        self._targets = target_rows
        self._results_by_task = result_rows
        self._user = user
        self._added = []

    async def execute(self, stmt):
        from app.models.chat import TaskResult
        from app.models.inventory import Device
        from app.models.rbac import User
        from app.models.tasks import TaskTarget

        entity = stmt.column_descriptions[0]["entity"]
        if entity is TaskTarget:
            return _Result(self._targets)
        if entity is TaskResult:
            # Return results for whichever task_id was most recently created or requested.
            if self._added:
                for tid in reversed(list(self._results_by_task.keys())):
                    if tid in self._results_by_task:
                        return _Result(self._results_by_task[tid])
            return _Result(next(iter(self._results_by_task.values()), []))
        if entity is Device:
            return _Result(list(self._devices.values()))
        if entity is User:
            return _Result([self._user] if self._user is not None else [])
        return _Result([])

    def add(self, obj):
        import uuid as _uuid

        from app.models.tasks import Task

        if isinstance(obj, Task) and obj.id is None:
            obj.id = _uuid.uuid4()
        self._added.append(obj)

    async def flush(self):
        return None

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_agent_loop_multi_round_cross_device_and_stop(monkeypatch):
    """Multi-round loop passes value-bearing evidence, hops devices, and stops on done=True."""
    import uuid as _uuid

    from app.ai.schemas import FollowupDone, Intent
    from app.core.enums import TaskStatus
    from app.models.inventory import Device
    from app.models.tasks import Task

    d1 = Device(
        id=_uuid.uuid4(),
        hostname="SW-CORE-01",
        management_ip="10.0.0.1",
        vendor="fake",
        platform="fake",
        enabled=True,
    )
    d2 = Device(
        id=_uuid.uuid4(),
        hostname="SW-ACCESS-01",
        management_ip="10.0.0.2",
        vendor="fake",
        platform="fake",
        enabled=True,
    )
    d1.tags = []
    d2.tags = []

    parent = Task(
        id=_uuid.uuid4(),
        task_type="OBSERVE",
        status=TaskStatus.VERIFYING.value,
        chat_session_id=_uuid.uuid4(),
        original_prompt="Where is IP 10.10.1.21 on SW-CORE-01?",
        source="chat",
        intent_json={
            "intent_version": "1.0",
            "operation": "observe",
            "targets": {"devices": ["SW-CORE-01"]},
            "actions": [{"capability": "arp.list", "parameters": {"ip_address": "10.10.1.21"}}],
            "reason": "initial arp",
        },
    )
    t_row = MagicMock()
    t_row.device_id = d1.id
    r0 = MagicMock()
    r0.device_id = d1.id
    r0.result_type = "arp_entries"
    r0.status = "SUCCESS"
    r0.result_json = {
        "arp_entries": [
            {"ip_address": "10.10.1.21", "mac_address": "84b8.02aa.bb01", "interface": "Vlan100"}
        ]
    }

    session = _MultiRoundSession([d1, d2], [t_row], {parent.id: [r0]})

    seen_prompts = []
    calls = {"n": 0}

    async def fake_interpret(
        self, message, *, context, inventory_digest, allow_done=False, followup_payload=None
    ):
        calls["n"] += 1
        seen_prompts.append((followup_payload, inventory_digest))
        if calls["n"] == 1:
            return Intent.model_validate(
                {
                    "intent_version": "1.0",
                    "operation": "observe",
                    "targets": {"devices": ["SW-ACCESS-01"]},
                    "actions": [
                        {"capability": "mac.list", "parameters": {"mac_address": "84b8.02aa.bb01"}}
                    ],
                    "reason": "check access switch MAC table",
                }
            )
        if calls["n"] == 2:
            return Intent.model_validate(
                {
                    "intent_version": "1.0",
                    "operation": "observe",
                    "targets": {"devices": ["SW-ACCESS-01"]},
                    "actions": [{"capability": "interface.summary", "parameters": {}}],
                    "reason": "check interface health on SW-ACCESS-01",
                }
            )
        return FollowupDone(done=True, reason="MAC and interface health collected")

    class _InlineRunner:
        async def execute_observe_inline(self, sess, follow_task):
            follow_task.status = TaskStatus.SUCCESS.value
            res = MagicMock()
            res.device_id = d2.id
            res.result_type = "mac_entries" if calls["n"] == 1 else "interfaces"
            res.status = "SUCCESS"
            res.result_json = (
                {
                    "mac_entries": [
                        {"mac_address": "84b8.02aa.bb01", "vlan_id": 100, "port": "Gi1/0/1"}
                    ]
                }
                if calls["n"] == 1
                else {
                    "interfaces": [
                        {"short_name": "Gi1/0/1", "oper_status": "up", "admin_status": "up"}
                    ]
                }
            )
            sess._results_by_task[follow_task.id] = [res]

    async def fake_resolve(self, targets):
        wanted = set(targets.devices)
        return [d for d in (d1, d2) if d.hostname in wanted]

    monkeypatch.setattr("app.ai.agent.AIService.interpret", fake_interpret)
    monkeypatch.setattr("app.inventory.resolver.TargetResolver.resolve", fake_resolve)

    rounds = await run_followup_rounds(session, parent, runner=_InlineRunner())
    assert len(rounds) == 2
    assert rounds[0].capabilities == ["mac.list"]
    assert rounds[0].devices == ["SW-ACCESS-01"]
    assert rounds[1].capabilities == ["interface.summary"]
    assert calls["n"] == 3
    # Round 0 evidence passed actual ARP values (not just keys) into follow-up interpretation.
    assert "84b8.02aa.bb01" in str(seen_prompts[0][0]["evidence_rounds"][0])
    assert len(seen_prompts[0][1]) == 2  # inventory_digest provided


@pytest.mark.asyncio
async def test_agent_loop_enforces_rbac_and_rejects_writes(monkeypatch):
    """Follow-ups must stop immediately on write intents or missing RBAC permissions."""
    import uuid as _uuid

    from app.ai.schemas import Intent
    from app.core.enums import TaskStatus
    from app.models.inventory import Device
    from app.models.rbac import Permission, Role, User
    from app.models.tasks import Task

    d1 = Device(
        id=_uuid.uuid4(),
        hostname="SW-01",
        management_ip="10.0.0.1",
        vendor="fake",
        platform="fake",
        enabled=True,
    )
    d1.tags = []
    perm = Permission(name="interface.list")
    role = Role(name="operator")
    role.permissions = [perm]
    user = User(id=_uuid.uuid4(), username="op", auth_provider="local", enabled=True)
    user.roles = [role]

    parent = Task(
        id=_uuid.uuid4(),
        task_type="OBSERVE",
        status=TaskStatus.VERIFYING.value,
        chat_session_id=_uuid.uuid4(),
        requester_id=user.id,
        original_prompt="Check SW-01",
        source="chat",
        intent_json={
            "targets": {"devices": ["SW-01"]},
            "actions": [{"capability": "interface.list", "parameters": {}}],
        },
    )
    t_row = MagicMock()
    t_row.device_id = d1.id
    r0 = MagicMock()
    r0.device_id = d1.id
    r0.result_type = "interfaces"
    r0.status = "SUCCESS"
    r0.result_json = {"interfaces": []}

    session = _MultiRoundSession([d1], [t_row], {parent.id: [r0]}, user=user)

    # 1. Operator lacks cli.diagnostic permission -> blocked.
    async def propose_forbidden_diag(*a, **k):
        return Intent.model_validate(
            {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": {"devices": ["SW-01"]},
                "actions": [
                    {"capability": "cli.diagnostic", "parameters": {"commands": ["show version"]}}
                ],
                "reason": "escalate",
            }
        )

    monkeypatch.setattr("app.ai.agent.AIService.interpret", propose_forbidden_diag)
    assert await run_followup_rounds(session, parent, runner=MagicMock()) == []

    # 2. Write intent -> blocked.
    async def propose_write(*a, **k):
        return Intent.model_validate(
            {
                "intent_version": "1.0",
                "operation": "change",
                "targets": {"devices": ["SW-01"]},
                "actions": [
                    {"capability": "interface.shutdown", "parameters": {"interface": "Gi1/0/15"}}
                ],
                "reason": "mutate",
            }
        )

    monkeypatch.setattr("app.ai.agent.AIService.interpret", propose_write)
    assert await run_followup_rounds(session, parent, runner=MagicMock()) == []


@pytest.mark.asyncio
async def test_agent_loop_deduplicates_repeated_action(monkeypatch):
    """Proposing the exact same capability+device+params as round 0 stops the loop."""
    import uuid as _uuid

    from app.ai.schemas import Intent
    from app.core.enums import TaskStatus
    from app.models.inventory import Device
    from app.models.tasks import Task

    d1 = Device(
        id=_uuid.uuid4(),
        hostname="SW-01",
        management_ip="10.0.0.1",
        vendor="fake",
        platform="fake",
        enabled=True,
    )
    d1.tags = []
    parent = Task(
        id=_uuid.uuid4(),
        task_type="OBSERVE",
        status=TaskStatus.VERIFYING.value,
        chat_session_id=_uuid.uuid4(),
        original_prompt="Check SW-01",
        source="chat",
        intent_json={
            "targets": {"devices": ["SW-01"]},
            "actions": [{"capability": "interface.list", "parameters": {}}],
        },
    )
    t_row = MagicMock()
    t_row.device_id = d1.id
    r0 = MagicMock()
    r0.device_id = d1.id
    r0.result_type = "interfaces"
    r0.status = "SUCCESS"
    r0.result_json = {"interfaces": []}
    session = _MultiRoundSession([d1], [t_row], {parent.id: [r0]})

    async def propose_duplicate(*a, **k):
        return Intent.model_validate(
            {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": {"devices": ["SW-01"]},
                "actions": [{"capability": "interface.list", "parameters": {}}],
                "reason": "repeat",
            }
        )

    async def fake_resolve(self, targets):
        return [d1]

    monkeypatch.setattr("app.ai.agent.AIService.interpret", propose_duplicate)
    monkeypatch.setattr("app.inventory.resolver.TargetResolver.resolve", fake_resolve)
    assert await run_followup_rounds(session, parent, runner=MagicMock()) == []

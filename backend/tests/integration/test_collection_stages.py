"""Facts and interface collection have independent, honest stage evidence."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from test_collection_coordination import _wait_run
from test_state_history import _device

from app.core.enums import CollectionStage, DeviceCollectionStatus
from app.database.session import get_sessionmaker
from app.models.history import DeviceCollectionState, InterfaceStateCurrent, InterfaceStateHistory
from app.models.inventory import Device


async def _run(client):
    response = await client.post("/api/v1/collection/run")
    assert response.status_code == 202, response.text
    run = await _wait_run(response.json()["id"])
    return {
        "devices_total": run.devices_total,
        "devices_succeeded": run.devices_succeeded,
        "devices_partial": run.devices_partial,
        "devices_failed": run.devices_failed,
    }


async def _states(device_id: str):
    async with get_sessionmaker()() as session:
        rows = (
            (
                await session.execute(
                    select(DeviceCollectionState).where(
                        DeviceCollectionState.device_id == device_id
                    )
                )
            )
            .scalars()
            .all()
        )
        return {row.stage: row for row in rows}


async def test_collection_refreshes_real_facts_and_stage_timestamps(client):
    device_id = await _device(client, "SW-STAGE-FACTS", "10.45.0.1")
    run = await _run(client)

    assert run["devices_succeeded"] >= 1
    states = await _states(device_id)
    assert states[CollectionStage.FACTS].status == DeviceCollectionStatus.SUCCESS
    assert states[CollectionStage.INTERFACES].status == DeviceCollectionStatus.SUCCESS
    assert states[CollectionStage.FACTS].last_succeeded_at is not None
    async with get_sessionmaker()() as session:
        device = await session.get(Device, device_id)
        assert device.model == "FAKE-9000"
        assert device.serial_number == "FAKE123456"
        assert device.os_version == "0.1"
        assert device.facts_updated_at == states[CollectionStage.FACTS].last_succeeded_at


async def test_independent_stage_failure_produces_partial_coverage(client, monkeypatch):
    from app.devices.fake.driver import FakeDriver

    async def failing_interfaces(self, filters=None):
        raise RuntimeError("password=never-store-this interface parser failed")

    monkeypatch.setattr(FakeDriver, "list_interfaces", failing_interfaces)
    device_id = await _device(client, "SW-STAGE-PARTIAL", "10.45.0.2")
    run = await _run(client)

    assert run["devices_partial"] >= 1
    assert run["devices_succeeded"] == 0
    states = await _states(device_id)
    assert states[CollectionStage.FACTS].status == DeviceCollectionStatus.SUCCESS
    assert states[CollectionStage.FACTS].last_succeeded_at is not None
    assert states[CollectionStage.INTERFACES].status == DeviceCollectionStatus.FAILED
    assert states[CollectionStage.INTERFACES].last_succeeded_at is None
    assert "never-store-this" not in states[CollectionStage.INTERFACES].error_message
    assert len(states[CollectionStage.INTERFACES].error_message) <= 512
    async with get_sessionmaker()() as session:
        assert (
            await session.execute(
                select(func.count(InterfaceStateCurrent.interface_name)).where(
                    InterfaceStateCurrent.device_id == device_id
                )
            )
        ).scalar_one() == 0


async def test_failed_refresh_preserves_and_marks_previous_observations_stale(client, monkeypatch):
    from app.devices.fake.driver import FakeDriver
    from app.inventory.observations import ObservationService

    device_id = await _device(client, "SW-STAGE-REFRESH", "10.45.0.3")
    await _run(client)
    async with get_sessionmaker()() as session:
        before = (
            (
                await session.execute(
                    select(InterfaceStateCurrent).where(
                        InterfaceStateCurrent.device_id == device_id
                    )
                )
            )
            .scalars()
            .all()
        )
        observed_at = before[0].last_seen_at
        history_count = (
            await session.execute(select(func.count(InterfaceStateHistory.id)))
        ).scalar_one()

    async def failing_interfaces(self, filters=None):
        raise RuntimeError("interface unavailable")

    monkeypatch.setattr(FakeDriver, "list_interfaces", failing_interfaces)
    await _run(client)

    async with get_sessionmaker()() as session:
        after = (
            (
                await session.execute(
                    select(InterfaceStateCurrent).where(
                        InterfaceStateCurrent.device_id == device_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(after) == 48
        assert after[0].last_seen_at == observed_at
        assert (
            await session.execute(select(func.count(InterfaceStateHistory.id)))
        ).scalar_one() == history_count
        observation = await ObservationService(session).get_device(
            device_id,
            include_interfaces=True,
            now=datetime.now(UTC),
        )
    evidence = {stage["stage"]: stage for stage in observation["collection"]["stages"]}
    assert evidence["FACTS"]["stale"] is False
    assert evidence["INTERFACES"]["stale"] is True
    assert observation["interfaces"]["count"] == 48


async def test_one_failed_device_does_not_abort_remaining_devices(client):
    failed_id = await _device(client, "SW-STAGE-FAIL", "10.45.0.4")
    good_id = await _device(client, "SW-STAGE-GOOD", "10.45.0.5")
    run = await _run(client)

    assert run["devices_failed"] >= 1
    assert run["devices_succeeded"] >= 1
    assert (await _states(failed_id))[CollectionStage.FACTS].status == DeviceCollectionStatus.FAILED
    assert (await _states(good_id))[
        CollectionStage.INTERFACES
    ].status == DeviceCollectionStatus.SUCCESS

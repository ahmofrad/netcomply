"""Collection evidence states and observation freshness contracts."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.enums import CollectionStage, DeviceCollectionStatus
from app.inventory.freshness import observation_stale
from app.models.history import DeviceCollectionState


def test_collection_states_match_persisted_contract():
    assert [stage.value for stage in CollectionStage] == ["FACTS", "INTERFACES"]
    assert [status.value for status in DeviceCollectionStatus] == [
        "NEVER_COLLECTED",
        "RUNNING",
        "SUCCESS",
        "PARTIAL",
        "FAILED",
    ]


def test_new_device_collection_state_has_no_fabricated_success_timestamp():
    state = DeviceCollectionState()

    # SQLAlchemy applies the NEVER_COLLECTED column default at insert time.
    assert state.last_attempted_at is None
    assert state.last_succeeded_at is None


def test_fresh_successful_observation_is_not_stale():
    now = datetime(2026, 11, 18, 12, tzinfo=UTC)

    assert not observation_stale(
        last_succeeded_at=now - timedelta(minutes=5),
        attempted_at=now - timedelta(minutes=5),
        now=now,
        stale_after_seconds=7200,
    )


@pytest.mark.parametrize("stale_after_seconds", [0, -1])
def test_invalid_staleness_threshold_is_rejected(stale_after_seconds):
    with pytest.raises(ValueError, match="stale_after_seconds"):
        observation_stale(
            last_succeeded_at=datetime.now(UTC),
            attempted_at=None,
            now=datetime.now(UTC),
            stale_after_seconds=stale_after_seconds,
        )


def test_missing_or_old_successful_observation_is_stale():
    now = datetime(2026, 11, 18, 12, tzinfo=UTC)

    assert observation_stale(
        last_succeeded_at=None, attempted_at=None, now=now, stale_after_seconds=7200
    )
    assert observation_stale(
        last_succeeded_at=now - timedelta(seconds=7201),
        attempted_at=now - timedelta(seconds=7201),
        now=now,
        stale_after_seconds=7200,
    )
    assert not observation_stale(
        last_succeeded_at=now - timedelta(seconds=7200),
        attempted_at=now - timedelta(seconds=7200),
        now=now,
        stale_after_seconds=7200,
    )


def test_failed_refresh_marks_previous_successful_evidence_stale():
    now = datetime(2026, 11, 18, 12, tzinfo=UTC)

    assert observation_stale(
        last_succeeded_at=now - timedelta(minutes=5),
        attempted_at=now,
        now=now,
        stale_after_seconds=7200,
    )


def test_staleness_threshold_must_cover_collection_interval():
    with pytest.raises(ValidationError, match="collection_stale_after_seconds"):
        Settings(
            collection_interval_seconds=3600,
            collection_stale_after_seconds=3599,
        )

    settings = Settings(
        collection_interval_seconds=3600,
        collection_stale_after_seconds=7200,
        collection_lease_seconds=7200,
    )
    assert settings.collection_stale_after_seconds == 7200
    assert settings.collection_lease_seconds == 7200

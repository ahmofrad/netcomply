"""Freshness of persisted observations; never a live-state guarantee."""

from datetime import datetime, timedelta


def observation_stale(
    *,
    last_succeeded_at: datetime | None,
    attempted_at: datetime | None,
    now: datetime,
    stale_after_seconds: int,
) -> bool:
    """A missing, old, or subsequently failed observation is stale evidence."""
    if stale_after_seconds <= 0:
        raise ValueError("stale_after_seconds must be positive")
    if last_succeeded_at is None:
        return True
    if attempted_at is not None and attempted_at > last_succeeded_at:
        return True
    return now - last_succeeded_at > timedelta(seconds=stale_after_seconds)

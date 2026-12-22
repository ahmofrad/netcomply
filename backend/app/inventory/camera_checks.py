"""Deterministic health and light compliance checks for cameras and NVRs.

The checks use only normalized driver data. They never add writes and never
guess missing data: unknown values stay unknown. Thresholds can be overridden
per site or device.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.inventory.camera_config import DEFAULT_THRESHOLDS, merged_thresholds


def _check(
    check_id: str,
    label: str,
    status: str,
    message: str,
    *,
    passed: bool | None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "label": label,
        "status": status,
        "passed": passed,
        "message": message,
    }


def _parse_device_time(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is None:
        return None  # local time without an offset cannot prove drift safely
    return parsed.astimezone(UTC)


def evaluate_camera_checks(
    *,
    facts: dict[str, Any] | None,
    health: dict[str, Any] | None,
    streams: list[dict[str, Any]] | None,
    storage: list[dict[str, Any]] | None,
    unread: list[str] | None = None,
    cert_not_after: datetime | None = None,
    recording: dict[str, Any] | None = None,
    retention: dict[str, Any] | None = None,
    thresholds: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    observed = now or datetime.now(UTC)
    checks: list[dict[str, Any]] = []
    facts = facts or {}
    health = health or {}
    unread = unread or []
    limits = merged_thresholds(thresholds)

    firmware = facts.get("os_version") or facts.get("hardware_version")
    if firmware:
        checks.append(
            _check("firmware", "Firmware", "ok", f"Firmware reported: {firmware}.", passed=True)
        )
    else:
        checks.append(
            _check(
                "firmware",
                "Firmware",
                "unknown",
                "Firmware version was not reported.",
                passed=None,
            )
        )

    if cert_not_after is None:
        checks.append(
            _check(
                "tls_certificate",
                "TLS certificate",
                "unknown",
                "TLS certificate expiry was not available.",
                passed=None,
            )
        )
    else:
        expiry = cert_not_after
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        days = int((expiry - observed).total_seconds() // 86400)
        warn_days = int(limits["cert_warning_days"])
        if days < 0:
            checks.append(
                _check(
                    "tls_certificate",
                    "TLS certificate",
                    "critical",
                    f"TLS certificate expired {abs(days)} day(s) ago.",
                    passed=False,
                )
            )
        elif days <= warn_days:
            checks.append(
                _check(
                    "tls_certificate",
                    "TLS certificate",
                    "warning",
                    f"TLS certificate expires in {days} day(s).",
                    passed=False,
                )
            )
        else:
            checks.append(
                _check(
                    "tls_certificate",
                    "TLS certificate",
                    "ok",
                    f"TLS certificate is valid for {days} day(s).",
                    passed=True,
                )
            )

    if health:
        problems = int(health.get("storage_problems") or 0)
        if problems > 0:
            checks.append(
                _check(
                    "storage_health",
                    "Storage health",
                    "critical",
                    f"{problems} storage device(s) report a problem.",
                    passed=False,
                )
            )
        elif storage:
            checks.append(
                _check(
                    "storage_health",
                    "Storage health",
                    "ok",
                    f"{len(storage)} storage device(s) report no problem.",
                    passed=True,
                )
            )
        else:
            checks.append(
                _check(
                    "storage_health",
                    "Storage health",
                    "warning",
                    "No camera storage was reported. Confirm whether storage is expected.",
                    passed=False,
                )
            )
    else:
        checks.append(
            _check(
                "storage_health",
                "Storage health",
                "unknown",
                "Health data was not reported.",
                passed=None,
            )
        )

    with_capacity = [
        row
        for row in (storage or [])
        if row.get("total_bytes") and row.get("free_bytes") is not None
    ]
    if not with_capacity:
        checks.append(
            _check(
                "storage_capacity",
                "Storage capacity",
                "unknown",
                "Storage capacity was not reported.",
                passed=None,
            )
        )
    else:
        low = []
        min_percent = limits["storage_min_free_percent"]
        for row in with_capacity:
            total = int(row["total_bytes"])
            free = int(row["free_bytes"])
            if total > 0 and (free / total) * 100.0 < min_percent:
                low.append(str(row.get("name") or "storage"))
        if low:
            checks.append(
                _check(
                    "storage_capacity",
                    "Storage capacity",
                    "warning",
                    f"Storage below {min_percent:g}% free space: {', '.join(low)}.",
                    passed=False,
                )
            )
        else:
            checks.append(
                _check(
                    "storage_capacity",
                    "Storage capacity",
                    "ok",
                    f"All reported storage has at least {min_percent:g}% free space.",
                    passed=True,
                )
            )

    if retention and retention.get("available"):
        days_left = retention.get("estimated_days_left")
        retention_warn_days = limits["retention_warn_days"]
        if days_left is not None and float(days_left) < retention_warn_days:
            checks.append(
                _check(
                    "storage_retention",
                    "Storage retention forecast",
                    "warning",
                    f"Estimated storage exhaustion in {float(days_left):.1f} day(s), "
                    f"below the {retention_warn_days:g}-day minimum.",
                    passed=False,
                )
            )
        elif days_left is not None:
            checks.append(
                _check(
                    "storage_retention",
                    "Storage retention forecast",
                    "ok",
                    f"Estimated storage exhaustion in {float(days_left):.1f} day(s).",
                    passed=True,
                )
            )
    elif retention is not None and retention.get("supported") is not False:
        checks.append(
            _check(
                "storage_retention",
                "Storage retention forecast",
                "unknown",
                str(retention.get("message") or "Storage retention forecast is not available."),
                passed=None,
            )
        )

    if streams is None:
        checks.append(
            _check(
                "streams",
                "Streams",
                "unknown",
                "Stream configuration was not reported.",
                passed=None,
            )
        )
    elif not streams:
        checks.append(
            _check(
                "streams",
                "Streams",
                "warning",
                "No video streams were reported.",
                passed=False,
            )
        )
    else:
        enabled = [row for row in streams if row.get("enabled") is not False]
        if not enabled:
            checks.append(
                _check(
                    "streams",
                    "Streams",
                    "critical",
                    "All reported video streams are disabled.",
                    passed=False,
                )
            )
        else:
            checks.append(
                _check(
                    "streams",
                    "Streams",
                    "ok",
                    f"{len(enabled)} of {len(streams)} stream(s) enabled.",
                    passed=True,
                )
            )

    if recording is not None and recording.get("supported") is not False:
        if not recording.get("available"):
            checks.append(
                _check(
                    "recording",
                    "Recording status",
                    "unknown",
                    str(recording.get("message") or "Recording status was not reported."),
                    passed=None,
                )
            )
        elif recording.get("recording") is True:
            tracks = recording.get("tracks_total")
            recording_tracks = recording.get("tracks_recording")
            detail = f" ({recording_tracks} of {tracks} track(s) recording)" if tracks else ""
            checks.append(
                _check(
                    "recording",
                    "Recording status",
                    "ok",
                    f"The camera is recording{detail}.",
                    passed=True,
                )
            )
        elif recording.get("recording") is False:
            checks.append(
                _check(
                    "recording",
                    "Recording status",
                    "warning",
                    "Recording is not active.",
                    passed=False,
                )
            )
        else:
            tracks = recording.get("tracks_total")
            rec_tracks = recording.get("tracks_recording")
            if tracks is not None and rec_tracks is not None:
                if rec_tracks > 0:
                    checks.append(
                        _check(
                            "recording",
                            "Recording status",
                            "ok",
                            f"{rec_tracks} of {tracks} track(s) are recording.",
                            passed=True,
                        )
                    )
                else:
                    checks.append(
                        _check(
                            "recording",
                            "Recording status",
                            "warning",
                            "No recording track is active.",
                            passed=False,
                        )
                    )
            else:
                checks.append(
                    _check(
                        "recording",
                        "Recording status",
                        "unknown",
                        "Recording state was not reported clearly.",
                        passed=None,
                    )
                )

    device_time = _parse_device_time(health.get("current_time"))
    raw_time = health.get("current_time")
    if device_time is None:
        message = (
            "Device time has no timezone offset; drift was not checked."
            if raw_time
            else "Device time was not reported."
        )
        checks.append(_check("clock", "Device clock", "unknown", message, passed=None))
    else:
        drift = abs((observed - device_time).total_seconds())
        clock_limit = limits["clock_drift_seconds"]
        if drift > clock_limit:
            checks.append(
                _check(
                    "clock",
                    "Device clock",
                    "warning",
                    f"Device clock differs from server time by {int(drift)} second(s) "
                    f"(limit {clock_limit:g}).",
                    passed=False,
                )
            )
        else:
            checks.append(
                _check(
                    "clock",
                    "Device clock",
                    "ok",
                    "Device clock matches server time within the configured limit.",
                    passed=True,
                )
            )

    cpu = health.get("cpu_usage_percent")
    memory = health.get("memory_usage_percent")
    if cpu is None and memory is None:
        checks.append(
            _check(
                "resources",
                "CPU and memory",
                "unknown",
                "CPU and memory usage were not reported.",
                passed=None,
            )
        )
    else:
        high = []
        if cpu is not None and float(cpu) >= limits["cpu_warn_percent"]:
            high.append(f"CPU {float(cpu):.0f}%")
        if memory is not None and float(memory) >= limits["memory_warn_percent"]:
            high.append(f"memory {float(memory):.0f}%")
        if high:
            checks.append(
                _check(
                    "resources",
                    "CPU and memory",
                    "warning",
                    f"High resource usage: {', '.join(high)}.",
                    passed=False,
                )
            )
        else:
            checks.append(
                _check(
                    "resources",
                    "CPU and memory",
                    "ok",
                    "Reported CPU and memory usage are below the configured limits.",
                    passed=True,
                )
            )

    if unread:
        checks.append(
            _check(
                "unread_data",
                "Unread data",
                "warning",
                f"Some data was not reported: {', '.join(unread)}.",
                passed=False,
            )
        )
    else:
        checks.append(
            _check(
                "unread_data",
                "Unread data",
                "ok",
                "All expected fields were reported.",
                passed=True,
            )
        )
    return checks


__all__ = ["DEFAULT_THRESHOLDS", "evaluate_camera_checks"]

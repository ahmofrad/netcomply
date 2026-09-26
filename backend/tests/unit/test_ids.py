"""ID strategy: UUIDv7 everywhere (DATA_MODEL.md §3), with 3.12 fallback."""

import uuid

from app.core.ids import _uuid7_fallback, new_uuid, prefixed_id


def test_new_uuid_returns_version_7():
    value = new_uuid()
    assert isinstance(value, uuid.UUID)
    assert value.version == 7


def test_fallback_produces_valid_v7():
    value = _uuid7_fallback()
    assert value.version == 7
    # variant bits must be 10xx
    assert (value.bytes[8] & 0xC0) == 0x80


def test_fallback_is_monotonic_ish():
    a = _uuid7_fallback()
    b = _uuid7_fallback()
    # UUIDv7 sorts by time first; consecutive ids should not go backwards in time.
    assert b.bytes[0:6] >= a.bytes[0:6]


def test_prefixed_id_format():
    value = new_uuid()
    assert prefixed_id("dev", value) == f"dev_{value.hex}"

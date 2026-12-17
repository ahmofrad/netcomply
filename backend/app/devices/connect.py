"""Shared device connection helper (DEVICE_DRIVERS.md §7).

Single place that: loads credential profile → resolves secret → builds driver
→ opens transport → enforces TOFU host key policy. Callers close the driver.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ValidationFailedError
from app.credentials.provider import get_secret_provider
from app.devices import registry
from app.devices.base.driver import ConnectionTarget, DeviceDriver
from app.devices.base.hostkeys import HostKeyPolicy
from app.devices.base.models import HostKeyInfo
from app.models.inventory import CredentialProfile, Device


async def open_device_driver(
    session: AsyncSession, device: Device
) -> tuple[DeviceDriver, HostKeyInfo | None]:
    if device.credential_profile_id is None:
        raise ValidationFailedError("Device has no credential profile assigned.")
    profile = await session.get(CredentialProfile, device.credential_profile_id)
    if profile is None or not profile.enabled:
        raise ValidationFailedError("Credential profile is missing or disabled.")

    secret = await get_secret_provider(profile.provider_type).get_device_secret(profile)
    driver = registry.create(device)
    target = ConnectionTarget(
        host=str(device.management_ip),
        port=device.transport_port,
        platform=device.platform,
        device_id=str(device.id),
        hostname=device.hostname,
        vdom=getattr(device, "vdom", None),
    )
    await driver.open(target, secret)
    try:
        host_key = await driver.get_host_key()
        if host_key is not None:
            await HostKeyPolicy(session).verify_or_enroll(device, host_key)
    except Exception:
        await driver.close()
        raise
    return driver, host_key

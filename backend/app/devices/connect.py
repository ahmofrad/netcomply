"""Shared device connection helper (DEVICE_DRIVERS.md §7).

Single place that: loads credential profile → resolves secret → builds driver
→ opens transport → enforces TOFU host key policy. Callers close the driver.
"""

from __future__ import annotations

from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AuthenticationFailedError, ValidationFailedError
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
    host = str(device.management_ip)
    from app.inventory.camera_config import (
        active_camera_cooldown,
        camera_platform,
        persist_camera_auth_failure,
    )

    if camera_platform(device):
        cooldown = await active_camera_cooldown(session, host)
        if cooldown is not None:
            raise AuthenticationFailedError(
                "Camera authentication is cooling down after a failed login. "
                f"Try again in {cooldown['remaining_seconds']} seconds."
            )
        handler = partial(persist_camera_auth_failure, device_id=device.id)
        set_handler = getattr(driver, "set_auth_failure_handler", None)
        if set_handler is not None:
            set_handler(handler)
    target = ConnectionTarget(
        host=host,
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

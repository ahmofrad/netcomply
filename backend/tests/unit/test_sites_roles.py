"""Site objects and predefined roles (DATA_MODEL.md §9, §9.2)."""

import pytest
from pydantic import ValidationError

from app.api.schemas import DeviceCreate, SiteCreate
from app.core.enums import DEVICE_ROLES, DeviceRole


class TestRoleValidation:
    def test_roles_are_predefined_enum(self):
        assert DeviceRole.ACCESS == "access"
        assert DeviceRole.CORE == "core"
        assert len(DEVICE_ROLES) == 12
        assert DeviceRole.SERVER == "server"
        assert DeviceRole.CAMERA == "camera"
        assert DeviceRole.NVR == "nvr"

    def test_valid_role_accepted_and_normalized(self):
        payload = DeviceCreate(
            hostname="SW-1",
            management_ip="10.0.0.1",
            vendor="fake",
            platform="fake",
            role="Access",
        )
        assert payload.role == "access"

    def test_role_synonym_spacing_normalized(self):
        payload = DeviceCreate(
            hostname="SW-1",
            management_ip="10.0.0.1",
            vendor="fake",
            platform="fake",
            role="Wireless Controller",
        )
        assert payload.role == "wireless_controller"

    def test_unknown_role_rejected(self):
        with pytest.raises(ValidationError) as exc:
            DeviceCreate(
                hostname="SW-1",
                management_ip="10.0.0.1",
                vendor="fake",
                platform="fake",
                role="galactic_battlestation",
            )
        assert "Allowed roles" in str(exc.value)

    def test_role_optional(self):
        payload = DeviceCreate(
            hostname="SW-1", management_ip="10.0.0.1", vendor="fake", platform="fake"
        )
        assert payload.role is None


class TestSiteRef:
    def test_site_object_shape(self):
        payload = DeviceCreate(
            hostname="SW-1",
            management_ip="10.0.0.1",
            vendor="fake",
            platform="fake",
            site={"name": "HQ", "create": True},
        )
        assert payload.site.name == "HQ"
        assert payload.site.create is True

    def test_site_create_defaults_false(self):
        payload = DeviceCreate(
            hostname="SW-1",
            management_ip="10.0.0.1",
            vendor="fake",
            platform="fake",
            site={"name": "HQ"},
        )
        assert payload.site.create is False

    def test_site_name_pattern_enforced(self):
        with pytest.raises(ValidationError):
            SiteCreate(name="bad name!")
        assert SiteCreate(name="HQ-1").name == "HQ-1"

    def test_site_null_allowed(self):
        payload = DeviceCreate(
            hostname="SW-1", management_ip="10.0.0.1", vendor="fake", platform="fake", site=None
        )
        assert payload.site is None

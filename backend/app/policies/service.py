"""Policy service (v0.4). Policies evaluate desired state on a schedule and
remediate only through approval-gated tasks (ADR-0006, TASK_LIFECYCLE §20).

v0.4 scope: condition = one read capability; remediation = one write
capability; remediation always approval-required (ADR-0004).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.capabilities import registry as capability_registry
from app.core.auth import CurrentUser
from app.core.enums import AuditEventType, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.core.logging import get_logger
from app.inventory.resolver import TargetResolver
from app.models.inventory import Device
from app.models.policies import Finding, Policy, PolicyRun
from app.models.tasks import Task

log = get_logger(__name__)

# Multi-vendor compliance conditions (read capabilities) and approval-gated remediations.
_ALLOWED_CONDITIONS = {
    "interface.unused_ports",
    "waf.cert.list",
    "waf.policy.list",
    "firewall.policy.list",
    "ntp.get",
    "syslog.get_servers",
    "ha.status",
    "camera.get_checks",
}
_ALLOWED_REMEDIATIONS = {
    "interface.shutdown",
    "interface.no_shutdown",
    "interface.set_description",
    "firewall.policy.set_status",
    "waf.policy.set_status",
}


class PolicyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)
        self.resolver = TargetResolver(session)

    # ------------------------------------------------------------------ CRUD

    async def create(
        self,
        *,
        name: str,
        description: str,
        target_selector: dict[str, Any],
        condition: dict[str, Any],
        remediation: dict[str, Any] | None,
        enabled: bool,
        schedule_seconds: int,
        created_by: uuid.UUID | None,
    ) -> Policy:
        self._validate(condition=condition, remediation=remediation)
        existing = (
            await self.session.execute(select(Policy).where(Policy.name == name))
        ).scalar_one_or_none()
        if existing is not None:
            raise NetcomplyError(
                "A policy with this name already exists.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=409,
            )
        policy = Policy(
            name=name,
            description=description,
            target_selector=target_selector,
            condition_json=condition,
            remediation_json=remediation,
            enabled=enabled,
            schedule_seconds=schedule_seconds,
            created_by=created_by,
        )
        self.session.add(policy)
        await self.audit.record(AuditEventType.POLICY_CREATED, metadata={"policy": name})
        await self.session.commit()
        return policy

    async def get(self, policy_id: uuid.UUID) -> Policy:
        policy = await self.session.get(Policy, policy_id)
        if policy is None or policy.archived_at is not None:
            raise NotFoundError("Policy not found.")
        return policy

    async def set_enabled(self, policy_id: uuid.UUID, enabled: bool) -> Policy:
        policy = await self.get(policy_id)
        policy.enabled = enabled
        await self.audit.record(
            AuditEventType.POLICY_UPDATED, metadata={"policy": policy.name, "enabled": enabled}
        )
        await self.session.commit()
        return policy

    async def findings(self, policy_id: uuid.UUID) -> list[Finding]:
        await self.get(policy_id)
        result = await self.session.execute(
            select(Finding)
            .where(Finding.policy_id == policy_id)
            .order_by(Finding.last_seen_at.desc())
        )
        return list(result.scalars().all())

    @staticmethod
    def _validate(condition: dict[str, Any], remediation: dict[str, Any] | None) -> None:
        capability_registry.get(condition.get("capability", ""))  # raises UNKNOWN_CAPABILITY
        if condition.get("capability") not in _ALLOWED_CONDITIONS:
            raise NetcomplyError(
                f"Policy conditions support: {sorted(_ALLOWED_CONDITIONS)}.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        if capability_registry.get(condition["capability"]).access != "read":
            raise NetcomplyError(
                "Policy conditions must be read-only capabilities.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        if remediation is not None:
            cap = remediation.get("capability", "")
            capability_registry.get(cap)
            if cap not in _ALLOWED_REMEDIATIONS:
                raise NetcomplyError(
                    f"Policy remediations support: {sorted(_ALLOWED_REMEDIATIONS)}.",
                    code=ErrorCode.VALIDATION_FAILED,
                    http_status=422,
                )
            if capability_registry.get(cap).access != "write":
                raise NetcomplyError(
                    "Policy remediation must be a write capability.",
                    code=ErrorCode.VALIDATION_FAILED,
                    http_status=422,
                )

    # -------------------------------------------------------------- evaluate

    async def evaluate(
        self, policy_id: uuid.UUID, *, trigger: str = "manual", actor: CurrentUser | None = None
    ) -> PolicyRun:
        from app.devices.connect import open_device_driver
        from app.execution.executor import execute_read_capability

        policy = await self.get(policy_id)
        cap = policy.condition_json["capability"]
        params = dict(policy.condition_json.get("parameters", {}))
        run = PolicyRun(
            policy_id=policy.id, started_at=datetime.now(UTC), trigger=trigger, status="RUNNING"
        )
        self.session.add(run)
        await self.session.flush()

        devices = await self.resolver.resolve_from_selector(policy.target_selector)
        run.devices_evaluated = len(devices)
        open_keys: set[tuple[uuid.UUID, str]] = set()

        for device in devices:
            if cap in {"interface.unused_ports", "camera.get_checks"}:
                result = await execute_read_capability(
                    driver=None,  # DB-backed history query
                    device=device,
                    capability_name=cap,
                    parameters=params,
                    session=self.session,
                    task_id=None,
                )
                if cap == "camera.get_checks":
                    for check in (result.data or {}).get("checks", []):
                        if check.get("status") not in {"warning", "critical"}:
                            continue
                        open_keys.add((device.id, f"camera:{check.get('id')}"))
                        await self._record_finding(
                            policy,
                            run,
                            device,
                            resource_type="camera_check",
                            resource_id=f"camera:{check.get('id')}",
                            detail={
                                "check": check.get("id"),
                                "status": check.get("status"),
                                "message": check.get("message"),
                            },
                        )
                    run.findings_count = len(open_keys)
                    continue
                for iface in (result.data or {}).get("interfaces", []):
                    open_keys.add((device.id, iface["name"]))
                    await self._record_finding(
                        policy,
                        run,
                        device,
                        resource_type="interface",
                        resource_id=iface["name"],
                        detail={
                            "short_name": iface.get("short_name"),
                            "description": iface.get("description"),
                            "down_days": iface.get("down_days"),
                            "state_since": iface.get("state_since"),
                        },
                    )
            else:
                # Multi-vendor live capability check (skip unsupported platforms cleanly)
                spec = capability_registry.get(cap)
                if device.platform not in spec.supported_platforms:
                    continue
                try:
                    driver, _ = await open_device_driver(self.session, device)
                except NetcomplyError as exc:
                    open_keys.add((device.id, f"connectivity:{device.hostname}"))
                    await self._record_finding(
                        policy,
                        run,
                        device,
                        resource_type="device",
                        resource_id=f"connectivity:{device.hostname}",
                        detail={"error_code": exc.code.value, "message": exc.message},
                    )
                    continue
                try:
                    exec_params = self._driver_params_for(cap)
                    result = await execute_read_capability(
                        driver=driver,
                        device=device,
                        capability_name=cap,
                        parameters=exec_params,
                        session=self.session,
                        task_id=None,
                    )
                finally:
                    await driver.close()

                for item in self._evaluate_capability_data(cap, device, result.data or {}, params):
                    open_keys.add((device.id, item["resource_id"]))
                    await self._record_finding(
                        policy,
                        run,
                        device,
                        resource_type=item["resource_type"],
                        resource_id=item["resource_id"],
                        detail=item["detail"],
                    )
            run.findings_count = len(open_keys)

        await self._resolve_closed_findings(policy, open_keys)

        task = None
        if policy.remediation_json and open_keys:
            task = await self._maybe_create_remediation(policy, devices, open_keys, actor)
            run.task_id = task.id if task else None

        run.status = "SUCCESS"
        run.finished_at = datetime.now(UTC)
        await self.audit.record(
            AuditEventType.POLICY_EVALUATED,
            task_id=run.task_id,
            metadata={
                "policy": policy.name,
                "trigger": trigger,
                "devices": run.devices_evaluated,
                "findings": run.findings_count,
            },
        )
        await self.session.commit()
        return run

    @staticmethod
    def _driver_params_for(cap: str) -> dict[str, Any]:
        return {}

    @staticmethod
    def _evaluate_capability_data(
        cap: str, device: Device, data: dict[str, Any], params: dict[str, Any]
    ) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        if cap == "waf.cert.list":
            min_days = int(params.get("min_days_remaining", 30))
            certs = data.get("waf_certs") or data.get("certs") or []
            for cert in certs:
                days = cert.get("days_remaining")
                status = str(cert.get("status") or "").lower()
                if status in {"expired", "expiring_soon"} or (
                    days is not None and int(days) <= min_days
                ):
                    findings.append(
                        {
                            "resource_type": "certificate",
                            "resource_id": str(cert.get("name") or "unknown-cert"),
                            "detail": {
                                "days_remaining": days,
                                "status": status or "expiring",
                                "valid_to": cert.get("valid_to"),
                            },
                        }
                    )
        elif cap == "waf.policy.list":
            require_block = bool(params.get("require_block_mode", True))
            if require_block:
                waf_pols = data.get("waf_policies") or data.get("policies") or []
                for pol in waf_pols:
                    if pol.get("monitor_mode") or str(pol.get("action") or "").lower() == "alert":
                        findings.append(
                            {
                                "resource_type": "waf_policy",
                                "resource_id": str(pol.get("name") or "unknown-waf-policy"),
                                "detail": {
                                    "action": pol.get("action"),
                                    "monitor_mode": bool(pol.get("monitor_mode")),
                                },
                            }
                        )
        elif cap == "firewall.policy.list":
            fw_pols = data.get("firewall_policies") or data.get("policies") or []
            for pol in fw_pols:
                if str(pol.get("status") or "enable").lower() != "enable":
                    continue
                if str(pol.get("action") or "").lower() != "accept":
                    continue
                src = {
                    str(s.get("name") if isinstance(s, dict) else s).lower()
                    for s in (pol.get("srcaddr") or [])
                }
                dst = {
                    str(s.get("name") if isinstance(s, dict) else s).lower()
                    for s in (pol.get("dstaddr") or [])
                }
                svc = {
                    str(s.get("name") if isinstance(s, dict) else s).lower()
                    for s in (pol.get("service") or [])
                }
                if "all" in src and "all" in dst and "all" in svc:
                    findings.append(
                        {
                            "resource_type": "firewall_policy",
                            "resource_id": str(pol.get("name") or pol.get("policyid") or "any-any"),
                            "detail": {"action": "accept", "any_any_service_all": True},
                        }
                    )
        elif cap == "ntp.get":
            raw_services = data.get("services")
            svc_obj = raw_services if isinstance(raw_services, dict) else data
            raw_servers = (
                svc_obj.get("ntp_servers") if "ntp_servers" in svc_obj else svc_obj.get("servers")
            )
            servers = [str(s) for s in (raw_servers or []) if s]
            required = [str(s) for s in (params.get("required_servers") or []) if s]
            missing = [s for s in required if s not in servers]
            if not servers or missing:
                findings.append(
                    {
                        "resource_type": "ntp",
                        "resource_id": f"ntp:{device.hostname}",
                        "detail": {"configured_servers": servers, "missing": missing},
                    }
                )
        elif cap == "syslog.get_servers":
            raw_services = data.get("services")
            svc_obj = raw_services if isinstance(raw_services, dict) else data
            raw_servers = (
                svc_obj.get("syslog_servers")
                if "syslog_servers" in svc_obj
                else svc_obj.get("servers")
            )
            servers = [str(s) for s in (raw_servers or []) if s]
            required = [str(s) for s in (params.get("required_servers") or []) if s]
            missing = [s for s in required if s not in servers]
            if not servers or missing:
                findings.append(
                    {
                        "resource_type": "syslog",
                        "resource_id": f"syslog:{device.hostname}",
                        "detail": {"configured_servers": servers, "missing": missing},
                    }
                )
        elif cap == "ha.status":
            ha = data.get("ha_status") or data
            mode = str(ha.get("ha_mode") or "").lower()
            sync = str(ha.get("sync_status") or "").lower()
            if mode not in {"", "standalone"} and sync not in {"in-sync", "synchronized"}:
                findings.append(
                    {
                        "resource_type": "ha_cluster",
                        "resource_id": f"ha:{device.hostname}",
                        "detail": {"ha_mode": mode, "sync_status": sync},
                    }
                )
        return findings

    async def _record_finding(
        self,
        policy: Policy,
        run: PolicyRun,
        device: Device,
        *,
        resource_type: str,
        resource_id: str,
        detail: dict[str, Any],
    ) -> None:
        existing = (
            await self.session.execute(
                select(Finding).where(
                    Finding.policy_id == policy.id,
                    Finding.device_id == device.id,
                    Finding.resource_id == resource_id,
                )
            )
        ).scalar_one_or_none()
        now = datetime.now(UTC)
        opened = False
        if existing is None:
            opened = True
            self.session.add(
                Finding(
                    policy_id=policy.id,
                    policy_run_id=run.id,
                    device_id=device.id,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    status="OPEN",
                    detail_json=detail,
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
            await self.audit.record(
                AuditEventType.FINDING_OPENED,
                device_id=device.id,
                metadata={"policy": policy.name, "resource": resource_id},
            )
        else:
            if existing.status == "RESOLVED":
                existing.status = "OPEN"
                existing.resolved_at = None
                opened = True
            existing.last_seen_at = now
            existing.detail_json = detail
            existing.policy_run_id = run.id
        if opened and resource_type == "camera_check":
            from app.notifications.service import notify_alert

            try:
                await notify_alert(
                    self.session,
                    kind="camera_finding",
                    title=f"Policy camera finding: {device.hostname}",
                    body=(
                        f"Policy {policy.name} opened camera check "
                        f"{detail.get('check') or resource_id}: "
                        f"{detail.get('message') or detail.get('status')}"
                    ),
                )
            except Exception as exc:
                log.warning(
                    "camera_policy_alert_failed",
                    error=str(exc)[:200],
                )

    async def _resolve_closed_findings(
        self, policy: Policy, open_keys: set[tuple[uuid.UUID, str]]
    ) -> None:
        current_open = (
            (
                await self.session.execute(
                    select(Finding).where(Finding.policy_id == policy.id, Finding.status == "OPEN")
                )
            )
            .scalars()
            .all()
        )
        now = datetime.now(UTC)
        for finding in current_open:
            if (finding.device_id, finding.resource_id) not in open_keys:
                finding.status = "RESOLVED"
                finding.resolved_at = now
                await self.audit.record(
                    AuditEventType.FINDING_RESOLVED,
                    device_id=finding.device_id,
                    metadata={"policy": policy.name, "resource": finding.resource_id},
                )

    async def _maybe_create_remediation(
        self,
        policy: Policy,
        devices: list[Device],
        open_keys: set[tuple[uuid.UUID, str]],
        actor: CurrentUser | None,
    ) -> Task | None:
        """One remediation task per affected device; skipped while a previous
        remediation task for this policy is still non-terminal."""
        existing_run = (
            await self.session.execute(
                select(PolicyRun)
                .where(PolicyRun.policy_id == policy.id, PolicyRun.task_id.is_not(None))
                .order_by(PolicyRun.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing_run is not None:
            prior = await self.session.get(Task, existing_run.task_id)
            if prior is not None and TaskStatus(prior.status) not in (
                TaskStatus.SUCCESS,
                TaskStatus.PARTIAL,
                TaskStatus.FAILED,
                TaskStatus.REJECTED,
                TaskStatus.CANCELLED,
                TaskStatus.EXPIRED,
            ):
                log.info("policy_remediation_pending", policy=policy.name)
                return None  # prior remediation still in flight

        from app.tasks.service import TaskService

        by_device: dict[uuid.UUID, list[str]] = {}
        for device_id, resource in open_keys:
            by_device.setdefault(device_id, []).append(resource)

        task: Task | None = None
        remediation = policy.remediation_json or {}
        rem_cap = remediation["capability"]
        for device_id, resources in by_device.items():
            actions = [
                {
                    "capability": rem_cap,
                    "parameters": (
                        {"name": r, "status": "disable"}
                        if rem_cap in {"firewall.policy.set_status", "waf.policy.set_status"}
                        else {"interface": r}
                    ),
                }
                for r in resources
                if not r.startswith("connectivity:")
            ]
            if not actions:
                continue
            task = await TaskService(self.session, _get_runner()).create_explicit(
                task_type="CHANGE",
                targets={"devices": [str(device_id)]},
                actions=actions,
                requester_id=actor.id if actor else None,
                current_user=actor,
                source="policy",
                source_metadata={"policy_id": str(policy.id), "policy_name": policy.name},
            )
            await self.audit.record(
                AuditEventType.POLICY_REMEDIATION_TASK,
                task_id=task.id,
                metadata={
                    "policy": policy.name,
                    "device_id": str(device_id),
                    "findings": len(resources),
                },
            )
        return task

    async def runs(self, policy_id: uuid.UUID) -> list[PolicyRun]:
        await self.get(policy_id)
        result = await self.session.execute(
            select(PolicyRun)
            .where(PolicyRun.policy_id == policy_id)
            .order_by(PolicyRun.started_at.desc())
            .limit(20)
        )
        return list(result.scalars().all())

    # Kept last in the class body: annotations above must resolve `list` to
    # the builtin, not this method (mypy class-scope lookup).
    async def list(self) -> list[Policy]:
        result = await self.session.execute(
            select(Policy).where(Policy.archived_at.is_(None)).order_by(Policy.name)
        )
        return list(result.scalars().all())


def _get_runner():
    from app.execution.runner import get_runner

    return get_runner()

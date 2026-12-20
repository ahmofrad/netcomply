# Goal: full device-type coverage from NetBox

Status: active. Started 2026-12-16.
Scope decision: **full read and write support** for each device type, added one
type at a time through the normal plan → approval → pre-check → execute →
verify path.
First target: **Cisco Secure Firewall Threat Defense (FTD)**.

## NetBox findings (read 2026-12-16 through the `netbox` MCP server)

Read-only calls: `netbox_search_devices`, `netbox_device_by_role` with each
role name. The switch list stops at the tool limit of 100 rows, so counts
marked "≥" are lower bounds. "With IP" means the row has a primary IP.

| Role | Vendor / model seen | Count | With IP | Netcomply today |
|---|---|---|---|---|
| Firewall | Fortinet FortiGate 60F, 100F, 1800F, 200G | 45 | 32 | Supported (`fortinet`/`fortios`, firewall) |
| Firewall | Cisco Secure Firewall 3110 Threat Defense | 4 | 4 | **Not supported** |
| Switch | Cisco Catalyst 2960-X, 3560, 3750, 3850, 9200L, SF500 | 76 | 30 | Supported (`cisco`/`ios`, `iosxe`, switch) |
| Switch | Hikvision, Uniview, Planet, Linksys, UTPO, onv | 24 | 0 | **Not supported** |
| Router | MikroTik CCR-1016 | 3 | 0 | **Not supported** |
| Server | HPE/HP ProLiant DL360/DL380 G7–G10 | 42 | 35 | **Not supported** |
| Storage | HPE/HP MSA 2040/2050/2060, D2700/D3610 enclosures | 16 | 8 | **Not supported** |
| PDU | Generic PDU | 13 | 0 | **Not supported** |
| Camera | Hikvision DS-2CD, Dahua | 100 | 95 | **Not supported** |
| NVR | Hikvision, Uniview, Dahua, Exsem | 64 | 34 | **Not supported** |
| Patch panel | Generic copper / fiber | 44 | 0 | **Not supported** |

All NetBox rows have `platform: null`. Mapping must use manufacturer plus
model/device type, the same way the current switch import works.

## Rules for every device type

Each type is one goal item. Do not start the next type until the current one
meets `AGENTS.md` §29 and the checklist in `DEVICE_DRIVERS.md` §24.

1. PRD scope: confirm the type is in scope. Out-of-scope vendors need an
   explicit PRD change before code.
2. Enums and catalog: add vendor/platform identifiers, `device_type`, and
   any missing `DeviceRole` values (update `STATES.md`, `DATA_MODEL.md`,
   `API.md`, and the frontend form together).
3. Transport and auth: pick SSH or HTTPS, document auth mapping, TLS or
   host-key policy, timeouts, and error translation. Never log secrets.
4. Driver: implement `DeviceDriver`, register in `app/devices/__init__.py`,
   and declare supported capabilities.
5. Reads: normalized facts and list/get reads with fixtures from sanitized
   data. No LLM as parser.
6. Writes: only capabilities with a reliable verification and rollback path.
   Every write uses the standard plan, approval, fresh pre-check, lock,
   execute, verify, and audit flow. No write bypass.
7. Tests: unit fixtures, failure paths (timeout, auth, bad response, partial
   result), integration through the fake/transport layer, and audit events.
8. NetBox import: map the role/vendor/platform to the new type; keep the
   import preview/confirm flow and its conflict checks.
9. Docs: `DEVICE_DRIVERS.md`, `CAPABILITIES.md` support matrix, `SECURITY.md`
   notes, `TESTING.md`, `.env.example` if settings are added.
10. Live validation against a lab device is recorded in the driver section.
    Automated tests never touch real devices.

## Ordered items

### 1. Cisco Secure Firewall Threat Defense (FTD) — IMPLEMENTED (lab validation pending)

Target: 4 devices, all with a management IP (for example `Afra-FTD-01`).
First driver for a Cisco firewall that does not run IOS/IOS-XE.

- [x] Research: choose the management path (FDM REST API vs FMC) and the
      supported API version; list exact endpoints for token auth, device
      facts, interfaces, and interface writes plus deploy jobs.
- [x] Decide how write changes are deployed and verified (FDM pending change
      and deploy job). Define rollback for each write capability.
- [x] PRD/CAPABILITIES scope note for Cisco FTD platform `ftd`.
- [x] Add `vendor=cisco`, `platform=ftd`, `device_type=firewall`,
      transport `https` to schemas, driver registry, frontend form, and
      device validation.
- [x] NetBox import: map role `firewall` + Cisco Secure Firewall model to
      `ftd`; never map an FTD to `iosxe`.
- [x] Driver module (`app/devices/cisco_ftd/` or agreed path): token auth and
      refresh, TLS handling, `device.get_facts`, `interface.list`,
      `interface.get`, LLDP/neighbors if supported.
- [x] Writes: `interface.shutdown`, `interface.no_shutdown`,
      `interface.set_description` with pre-check, verification, rollback,
      and deploy-job handling.
- [x] Unit fixtures for FMC responses and failure paths; integration tests;
      audit events.
- [ ] Live lab validation note in `DEVICE_DRIVERS.md`.
- [x] Docs: new `DEVICE_DRIVERS.md` section, `CAPABILITIES.md` support
      matrix, `SECURITY.md` TLS/auth notes, `TESTING.md`.

### 2. HPE ProLiant servers (iLO / Redfish) — IMPLEMENTED (lab validation pending)

Target: 42 devices, 35 with a management IP.

- [x] Research: choose Redfish endpoints for facts, health, NICs, and power;
      document auth, TLS, and error handling.
- [x] Add `server` role/device type, `vendor=hpe`, `platform=ilo`, and
      `transport=https` (enum, migration 0025, schemas, frontend form).
- [x] Driver module (`app/devices/hpe_ilo/`): Basic auth, TLS TOFU/CA, facts,
      NIC list/get, health summary, graceful power on/off.
- [x] Define safe writes: `server.power_on` (MEDIUM) and `server.power_off`
      (HIGH, GracefulShutdown), approval required, protected devices blocked,
      polling verification, inverse rollback metadata. Restart not supported.
- [x] NetBox import: `device_kind=server` reads the `server` role, maps HPE/HP
      ProLiant to `hpe`/`ilo`/`server`/`https` 443, and reports other servers
      as unsupported.
- [x] Unit fixtures and failure paths; integration tests for device create,
      health read, power write flow, and protected-device block.
- [ ] Live lab validation note in `DEVICE_DRIVERS.md`.
- [x] Docs: `DEVICE_DRIVERS.md` §25i, `CAPABILITIES.md`, `SECURITY.md`,
      `TESTING.md`, `STATES.md`, `DATA_MODEL.md`, `API.md`, `.env.example`.

### 3. HPE MSA storage

Target: 16 devices, 8 with a management IP.
Open questions: management path (SSH CLI vs REST), read-only first, and
whether storage is in the network-change scope or inventory/monitoring only.

### 4. MikroTik RouterOS routers

Target: 3 devices, none have a management IP in NetBox yet.
Open questions: SSH or RouterOS API; router role already exists as
`edge`/`core`; define safe read capabilities and write scope.

### 5. Hikvision and Dahua cameras

Target: 100 devices returned, 95 with an IP.
Open questions: PRD scope (physical security devices), read-only health and
facts via ISAPI/ONVIF/HTTP API; write support needs explicit privacy/safety
rules.

### 6. NVRs (Hikvision, Uniview, Dahua, Exsem)

Target: 64 devices returned, 34 with an IP.
Depends on the camera API decision; likely read-only health/recording status
first.

### 7. Non-Cisco access switches

Target: Hikvision, Uniview, Planet, Linksys, UTPO, onv; 24 rows returned, none
with a management IP yet.
Open questions: many are unmanaged or web-only; decide between "inventory
only / unsupported" and a read driver per vendor. Do not guess a platform.

### 8. PDUs

Target: 13 Generic PDUs, none with an IP.
Open questions: protocol (SNMP or HTTP), value of power control writes, and
whether this stays inventory-only.

### 9. Passive patch panels

Target: 44 Generic copper/fiber panels, no IP, no software.
Decision: inventory-only, no driver, no connection. Track as a NetBox
inventory category, not a device driver.

## Item 1 scope and interface-write plan (researched 2026-12-16)

Research sources: Cisco "Secure Firewall REST API Introduction" and the FMC
REST API Quick Start Guide (devicerecords, physicalinterfaces, PUT
physicalinterfaces, deploymentrequests, job/taskstatuses), plus the token
guide (`generatetoken` / `refreshtoken`).

### Scope

- Platform: `cisco` / `ftd`, device type `firewall`, transport HTTPS.
- Management path: **FMC REST API**. The FMC URL is a deployment setting
  (`NETCOMPLY_FTD_FMC_URL`). One FMC manages many FTDs. The driver matches the
  Netcomply device to the FMC device record by hostname (`hostName` / `name`
  filter, then full list) or by the device's management IP.
- Credentials in the device credential profile are FMC API user name and
  password. They are used only for `generatetoken`; they are never logged.
- TLS verification is on by default (`NETCOMPLY_FTD_FMC_VERIFY_TLS=true`).
  FMC is a shared manager, not the FTD itself, so SSH host-key TOFU does not
  apply (`get_host_key` returns None).
- No SSH transport. An `ftd` device with transport `ssh` has no driver.
- Device row `management_ip` remains the FTD management IP from NetBox.

### FMC API calls used

```text
POST /api/fmc_platform/v1/auth/generatetoken   Basic auth; empty body.
     Response 204; headers X-auth-access-token, X-auth-refresh-token,
     DOMAIN_UUID.
POST /api/fmc_platform/v1/auth/refreshtoken    On 401: send both token
     headers, take the new tokens from the response, retry once. If refresh
     fails, log in again with the profile credentials.
GET  /api/fmc_config/v1/domain/{domain}/devices/devicerecords
     filter=hostName:<hostname> then name:<hostname>; expanded=true.
     Fields used: id, name, hostName, managementIp, model, serialNumber,
     softwareVersion.
GET  /api/fmc_config/v1/domain/{domain}/devices/devicerecords/{id}/physicalinterfaces
     expanded=true, limit=1000, paged by offset. Fields used: id, name,
     ifname, description, enabled, mode, managementOnly.
PUT  /api/fmc_config/v1/domain/{domain}/devices/devicerecords/{id}/physicalinterfaces/{ifaceId}
     Send the full interface object read from FMC with only the changed
     fields (enabled or description).
GET  /api/fmc_config/v1/domain/{domain}/deployment/deployabledevices?expanded=true
     Find this device and its pending-change version.
POST /api/fmc_config/v1/domain/{domain}/deployment/deploymentrequests
     {"type":"DeploymentRequest","version":"<version>",
      "deviceList":["<device id>"],"forceDeploy":false,
      "ignoreWarning":false,"deploymentNote":"Netcomply interface change"}
     Response 202; task id is metadata.task.id.
GET  /api/fmc_config/v1/domain/{domain}/job/taskstatuses/{taskId}
     Poll until status is Deployed/Completed/Success/Succeeded or a failure
     status appears, bounded by NETCOMPLY_FTD_FMC_DEPLOY_TIMEOUT_SECONDS.
```

### Interface-write plan

Capabilities: `interface.shutdown`, `interface.no_shutdown`,
`interface.set_description`. They stay on the standard path: plan with
current state and rollback metadata -> human approval -> fresh pre-check ->
device write lock -> apply -> verify -> audit.

1. Pre-check reads the interface from FMC. Missing interface or protected
   device blocks at planning. Safety also treats `managementOnly=true` as an
   uplink flag so management interfaces hard-block `interface.shutdown`.
2. Apply reads the raw FMC interface object, changes only `enabled`
   (`false`/`true`) or `description`, and PUTs the object back.
3. FMC only saves a pending change. The driver then reads
   `deployabledevices` for this device, gets the version, POSTs a
   `DeploymentRequest` with `forceDeploy=false` and `ignoreWarning=false`,
   and polls the task until it finishes.
4. A failed or timed-out deployment raises an error; the execution marks the
   item failed and verification does not claim success.
5. Verification re-reads the interface from FMC after deployment.
6. Rollback uses the existing inverse capability (`interface.no_shutdown` for
   shutdown; `interface.set_description` with the old description).
   Rollback also deploys because every write goes through the same deploy
   step.
7. Limits: live link/oper state is not in the FMC config API; normalized
   `oper_status` is `unknown`. No `cli.show`, config backup, VLAN/neighbor
   reads, or firewall policy capabilities for `ftd` in this change.
8. Tests use `httpx.MockTransport` fixtures built from the documented FMC
   response shapes. No live FTD/FMC validation was done in this change; a lab
   validation note is still required before production use.

## Item 2 scope and write plan (researched 2026-12-17)

Research sources: HPE iLO 5 Redfish API reference (ComputerSystem,
ComputerSystem.Reset, Manager, Chassis Power/Thermal, EthernetInterface) and
HPE Redfish authentication/session documentation. iLO supports HTTP Basic
authentication and Redfish sessions; this change uses Basic auth over HTTPS to
keep the client stateless.

### Scope

- Platform: `hpe` / `ilo`, device type `server`, role `server`, transport HTTPS
  (default port 443). One iLO manages one ProLiant server.
- Credentials: the device credential profile holds the iLO user name and
  password. They are used only for HTTP Basic auth over HTTPS and are never
  logged. A missing user name fails before any request.
- TLS: verification is off by default for self-signed TOFU labs, with the peer
  certificate SHA-256 fingerprint pinned through the existing host-key policy.
  `NETCOMPLY_ILO_VERIFY_TLS=true` or `NETCOMPLY_ILO_CA_BUNDLE` enforces PKI
  verification. Timeouts: `NETCOMPLY_ILO_TIMEOUT_SECONDS` (30); power polling:
  `NETCOMPLY_ILO_POWER_TIMEOUT_SECONDS` (120) and
  `NETCOMPLY_ILO_POWER_POLL_SECONDS` (2).

### Redfish API calls used

```text
GET /redfish/v1/Systems/1/              fallback: /redfish/v1/Systems/ first
                                        sole member; zero or multiple fail
GET /redfish/v1/Managers/1/             FirmwareVersion (iLO), Status.Health
GET /redfish/v1/Chassis/1/              fallback single member
GET /redfish/v1/Chassis/1/Power/        PowerControl PowerConsumedWatts,
                                        PowerSupplies (Name, Status, output W)
GET /redfish/v1/Chassis/1/Thermal/      Temperatures (Name, ReadingCelsius, Status)
GET /redfish/v1/Systems/1/EthernetInterfaces/
GET /redfish/v1/Systems/1/EthernetInterfaces/{id}/
     Fields: Id/Name, Description, InterfaceEnabled, LinkStatus, SpeedMbps,
     Status.State
POST /redfish/v1/Systems/1/Actions/ComputerSystem.Reset
     Body: {"ResetType": "On"} or {"ResetType": "GracefulShutdown"}
```

### Read capabilities

- `device.get_facts`: Model, SerialNumber, Manager FirmwareVersion (iLO).
- `interface.list`, `interface.get`: system NICs with admin state from
  InterfaceEnabled and Status.State, oper state from LinkStatus, speed.
- `system.get_health` (new, LOW, permission `system.get_health`): overall
  health, power state, BIOS and iLO firmware, memory/processor health rollup,
  power draw, power supplies, temperatures.

### Write plan

Capabilities: `server.power_on` (MEDIUM) and `server.power_off` (HIGH), both
approval-required, no parameters. They use the standard path: plan with current
power state and rollback metadata -> human approval -> fresh pre-check ->
device write lock -> graceful Redfish reset -> poll until the target PowerState
-> read-back verification -> audit. Planning and execution pre-check block
protected devices and refuse an action unless the current state is the expected
opposite state (already-in-state is NO_CHANGE). `server.power_off` uses
`GracefulShutdown` (not ForceOff). Rollback metadata is the inverse power
capability and restores power state only, not OS state or workloads.

`server.power_restart` is intentionally not implemented: a graceful restart
cannot be verified reliably from PowerState alone and has no reliable inverse.
Other writes (boot override, BIOS settings, iLO user management) are out of
scope for this change.

## Progress log

- 2026-12-16: Goal created from live NetBox reads.
- 2026-12-16: Item 1 scope and FMC API interface-write plan written.
- 2026-12-16: Item 1 implemented: FTD driver (`app/devices/cisco_ftd/`),
  platform `cisco`/`ftd`, capabilities for facts + interface reads and
  shutdown/no-shutdown/description writes with FMC deploy and task poll,
  NetBox firewall import mapping, frontend form option, tests and docs.
  Remaining before closing item 1: live lab validation against a real FMC
  and FTD.
- 2026-12-16: NetBox import labels, messages, and docs now say devices and
  firewalls instead of only switches. FTD device lookup falls back to the
  full device scan when an FMC filter query is rejected.
- 2026-12-16: NetBox import preview accepts `device_kind` (`switch` or
  `firewall`) from the API and chat wording, reads the matching NetBox role,
  and keeps the 100-candidate limit per preview.
- 2026-12-17: Item 2 scope and write plan written. Implemented HPE ProLiant
iLO driver (`app/devices/hpe_ilo/`), `hpe`/`ilo`/`server` platform and role
(migration 0025), `system.get_health`, approval-gated `server.power_on` and
`server.power_off` with protected-device blocks and polling verification,
NetBox `device_kind=server` import mapping (HPE ProLiant -> hpe/ilo), frontend
role/platform/selector updates, tests and docs. Remaining: live lab validation
against a real iLO.
- 2026-12-19: Item 2 integration tests rerun against the test Postgres:
  `tests/integration/test_hpe_ilo_ops.py` and
  `tests/integration/test_netbox_inventory_import.py` passed (16 passed).
  Live lab validation against a real iLO is still pending.

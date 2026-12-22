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

### 3. HPE MSA storage — IMPLEMENTED (read-only monitoring; lab validation pending)

Target: 16 storage rows, 8 with a management IP: HPE/HP MSA 2040/2050/2060
arrays plus D2700/D3610 expansion enclosures.

Decisions:
- Management path: **HTTPS XML API on port 443** (`/api/login` and
  `/api/show/...`). It works on MSA 2040, 2050, and 2060. It also lets a
  read-only `monitor` user read data; the SSH CLI needs a `standard` or
  `manage` user on some generations just to set XML output.
- Scope: **inventory and monitoring only, read-only**. No storage writes in
  this item. Deleting volumes, changing pools or disk groups, and controller
  actions can lose data or cause an outage and have no reliable inverse.
- Supported rows: HPE/HP MSA 2040, 2050, and 2060 controller arrays.
  D2700/D3610 expansion enclosures have no independent management path and
  stay unsupported/inventory-only in NetBox import.

- [x] Research: compare SSH CLI, HTTPS XML/JSON API, Redfish/Swordfish, and
      SNMP across MSA 2040/2050/2060; pick the common read path.
- [x] Answer scope questions: HTTPS XML API, read-only first, storage is
      monitoring-only (not a network-change target).
- [x] PRD/CAPABILITIES scope note for read-only storage monitoring.
- [x] Add `vendor=hpe`, `platform=msa`, `device_type=storage`,
      `role=storage` (role exists), and `transport=https` to schemas,
      driver registry, and frontend form. No new role migration is needed.
- [x] Driver module (`app/devices/hpe_msa/`): HTTPS XML API login,
      session key, TLS TOFU/CA, fixed read-only `show` allowlist, facts,
      health, pools, volumes, and disks.
- [x] NetBox import: `device_kind=storage` reads the `storage` role and maps
      HPE/HP MSA 2040/2050/2060 to `hpe`/`msa`/`storage`/`https` 443. Report
      D2700/D3610 enclosures and other storage rows as unsupported.
- [x] Unit fixtures and failure paths; integration tests for device create,
      reads, and read-only rejection; audit events.
- [x] Docs: `DEVICE_DRIVERS.md` (§25j), `CAPABILITIES.md`, `SECURITY.md`,
      `TESTING.md`, `PRD.md`, `STATES.md`, `API.md`, `.env.example`.
- [ ] Live lab validation against a real MSA array.

### 4. MikroTik RouterOS routers — IMPLEMENTED (lab validation pending)

Target: 3 devices (MikroTik CCR-1016), none have a management IP in NetBox yet.

Decisions:
- Management path: **SSH CLI on port 22**. It works on RouterOS v6.46+ and v7,
  is on by default, is encrypted, and reuses the existing Scrapli/asyncssh
  transport and SSH host-key TOFU policy. The binary API is off by default;
  its plain login sends the password as text on port 8728, and api-ssl (8729)
  needs a certificate or modern TLS clients fail. The REST API exists only on
  RouterOS v7 behind `www-ssl` with a certificate. No new transport type and
  no new dependency.
- Role: keep the existing `edge`/`core` roles. NetBox role `router` maps to
  `edge` by default; the operator can edit it.
- Read scope: facts, interfaces, resources, hardware health sensors, routes,
  ARP, neighbors, interface error counters, and redacted config export.
- Write scope: only `interface.shutdown`, `interface.no_shutdown`, and
  `interface.set_description` on the standard approval path. No routing,
  firewall, bridge/VLAN, address, user, reboot, or firmware writes.
- NetBox: add `device_kind=router`; map MikroTik RouterOS routers to
  `mikrotik`/`routeros`/`router`/SSH 22. Rows without a management IP stay
  unsupported until NetBox has a primary IP.
- [x] Research: compare SSH CLI, binary API, and REST API across RouterOS v6
      and v7; list the exact read and write commands.
- [x] Answer scope questions: SSH CLI, existing `edge`/`core` roles, read
      capabilities listed, interface writes only.
- [x] Add `vendor=mikrotik`, `platform=routeros`, `device_type=router`,
      transport `ssh` to schemas, driver registry, frontend form, and device
      validation. No new role and no migration.
- [x] Driver module (`app/devices/mikrotik_routeros/`): Scrapli asyncssh
      transport, host-key TOFU, deterministic `as-value` parsers, facts,
      interfaces, resources, environment, routes, ARP, neighbors, interface
      errors, config export/backup.
- [x] Define safe writes: `interface.shutdown`, `interface.no_shutdown`,
      `interface.set_description`; block IPv4/IPv6 management and default-route
      interfaces (recursive, VRF, and policy routes), bridge, VLAN, and bond
      member ports and logical interfaces, WAN/tunnel interfaces (WireGuard,
      PPPoE, LTE, GRE, EoIP, VXLAN, VRRP, IPIP, L2TP, SSTP, OpenVPN, PPTP),
      protected devices, and idempotent NO_CHANGE states; fail closed on
      unresolved default-route gateways.
- [x] Persist `shutdown_block_reason` in collected interface state and history
      (migration 0026), expose it in observations and planning evidence, and
      show it in the approval and result UI.
- [x] Follow-up reads and safety: IPv6 addresses/routes/neighbors, inspection
      capabilities (`ip.address.list`, `firewall.filter.list`,
      `firewall.nat.list`, `dhcp.get_bindings`, `bridge.host.list`,
      `vpn.ipsec.list`, `system.get_services`), fixed allow-listed `cli.show`,
      RouterOS export redaction patterns, lighter interface-error reads, and
      redacted per-sweep export snapshots with `config.drift`.
- [x] NetBox import: `device_kind=router` reads the `router` role and maps
      MikroTik routers to `mikrotik`/`routeros`/`router`/SSH 22; report other
      routers and rows without a management IP as unsupported.
- [x] Unit fixtures for v6 and v7 output and failure paths; integration tests
      for device create, reads, write flow, safety blocks, and audit events.
- [x] Docs: `DEVICE_DRIVERS.md` §25k, `CAPABILITIES.md`, `SECURITY.md`,
      `TESTING.md`, `PRD.md`, `STATES.md`, `API.md`, `.env.example` if settings
      are added.
- [ ] Live lab validation note in `DEVICE_DRIVERS.md` against a real CCR-1016.

### 5. Hikvision and Dahua cameras — IMPLEMENTED (read-only; follow-ups done; lab validation pending)

Target: 100 devices returned, 95 with an IP.
Decisions (researched 2026-12-21):
- Management path: vendor native HTTPS APIs. Hikvision cameras use ISAPI
  (`hikvision`/`isapi`), Dahua cameras use the CGI HTTP API
  (`dahua`/`dahua`). Both use HTTPS port 443 and HTTP Digest auth. ONVIF is
  not the primary path because many cameras ship with it disabled.
- Scope: **read-only inventory, health, streams, and storage monitoring**.
  Physical security devices are added to PRD scope for read-only monitoring;
  no camera write capability is included in this item. Privacy-affecting
  writes (privacy mask, lens/PTZ, recording, stream disable, reboot, firmware,
  users) need a separate PRD change and safety design.
- Identity: add `device_type=camera` and a new predefined role `camera`
  (migration `0027_device_role_camera`). Keep vendor values `hikvision` and
  `dahua`.
- NetBox import: add `device_kind=camera`; map role `camera` plus Hikvision
  DS-2CD/2DE/2DF/2DY/2XC (optional leading `i`) to
  `hikvision`/`isapi`/`camera`/`camera`/HTTPS 443 and Dahua to
  `dahua`/`dahua`/`camera`/`camera`/HTTPS 443. Other vendors, other Hikvision
  models, and rows without a management IP stay unsupported.
- Plan: item 5 scope plan below.

- [x] Research: Hikvision ISAPI and Dahua CGI HTTP APIs, auth, TLS, health,
      streams, storage, lockout behavior, and why ONVIF is not primary.
- [x] Answer scope questions: native HTTPS APIs, read-only monitoring only,
      new `camera` role and device type, no camera writes in this item.
- [x] PRD/CAPABILITIES scope note for read-only physical security cameras.
- [x] Add `vendor=hikvision`/`dahua`, `platform=isapi`/`dahua`,
      `device_type=camera`, `role=camera` (migration 0027), API schemas,
      driver registry, and frontend form options.
- [x] Driver modules (`app/devices/hikvision/driver.py` and
      `app/devices/dahua/driver.py`): HTTPS Digest auth, TLS TOFU/CA,
      bounded XML/key=value parsers, facts, health, streams, and storage.
- [x] Unit fixtures with sanitized Hikvision XML and Dahua key=value responses
      and failure paths; integration tests for device create, reads, no-write
      enforcement, NetBox camera preview/confirm, RBAC, and audit events.
- [x] Docs: `DEVICE_DRIVERS.md` §25l, `CAPABILITIES.md`, `SECURITY.md`,
      `TESTING.md`, `PRD.md`, `STATES.md`, `DATA_MODEL.md`, `API.md`,
      `.env.example`.
- [ ] Live lab validation against real Hikvision and Dahua cameras (blocked
      2026-12-22: no lab devices or credentials). Checklist is in
      `DEVICE_DRIVERS.md` §25l.
- [x] Follow-ups implemented: shared lockout-safe HTTP guard (per-host
      concurrency, transient-only retries, 401 cooldown); scheduled
      camera/NVR sweeps by role and site plus API filters; deterministic
      camera compliance checks; read-only Hikvision/Dahua NVR drivers;
      expanded Hikvision camera family and NVR NetBox import; NVR-camera
      links and `/devices/{id}/impact`; unread/unsupported data reporting in
      observations, checks, and task results. Migration
      `0028_camera_monitoring`.

### 6. NVRs (Hikvision and Dahua) — IMPLEMENTED (read-only; lab validation pending)

Target: 64 devices returned, 34 with an IP, including Hikvision, Uniview,
Dahua, and Exsem. Hikvision and Dahua NVRs are implemented through read-only
NVR subclasses; other vendors stay unsupported.

Decisions:
- Management path: same native HTTPS APIs as cameras. Hikvision NVRs use ISAPI
  (`hikvision`/`nvr`), Dahua NVRs use CGI (`dahua`/`nvr`), HTTPS 443, HTTP
  Digest, TLS TOFU/CA. One shared lockout-safe request guard applies.
- Scope: **read-only facts, health, configured streams, and storage**. No NVR
  channel, recording, or configuration writes and no video, audio, snapshots,
  or recordings.
- Identity: new predefined role `nvr` (migration `0028_camera_monitoring`),
  `device_type=nvr`, `platform=nvr`. Frontend form and device validation accept
  the role and platform.
- NetBox import: add `device_kind=nvr`; map Hikvision models DS-7xxx/8xxx/96xx
  to `hikvision`/`nvr`/`nvr`/`nvr`/HTTPS 443 and Dahua NVR/HCVR models to
  `dahua`/`nvr`/`nvr`/`nvr`/HTTPS 443. Other NVR vendors and unsupported models
  stay unsupported.
- Links: camera records with explicit reviewed NVR fields or an NVR parent
  create `camera_links` rows on confirmation. Links resolve after all imported
  devices exist, independent of preview order.

- [x] Add `nvr` role (migration 0028), platform, device type, schemas, frontend
      role/type/platform/vendor options, and NetBox NVR selector option.
- [x] Add read-only Hikvision/Dahua NVR subclasses registered on platform `nvr`.
- [x] Add camera evidence/checks, unread reporting, role/site sweep filters,
      NVR-camera links, `/devices/{id}/impact`, and camera.get_checks.
- [x] Unit and integration tests; docs and `.env.example` updates.
- [ ] Live lab validation against real Hikvision and Dahua NVRs (blocked
      2026-12-22: no lab devices or credentials). Checklist is in
      `DEVICE_DRIVERS.md` §25l.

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

## Item 3 scope plan (researched 2026-12-19)

Research sources: HP MSA 2040 CLI Reference Guide, HPE MSA 1050/2050 CLI
Reference Guide, HPE MSA 1060/2060/2062 CLI Reference Guide and Storage
Management Guide, HPE MSA 1060/2060/2062 Redfish/Swordfish API Guide, and HPE
community notes on MSA 2050 API support.

### Scope answers

- **Management path: HTTPS XML API, not SSH CLI, Redfish, or SNMP.**
  MSA 2040, 2050, and 2060 document the HTTPS API on port 443: log in with
  `/api/login`, then send `GET /api/show/<command>` with the returned
  `sessionKey` header. The XML output format (`dataType: ipa`) is the
  documented scripting format across these generations. Redfish/Swordfish is
  documented only for the MSA 1060/2060/2062 generation, not 2040/2050, so it
  cannot be the common path. SNMP is read-only but gives limited storage
  inventory and is not the primary management API. SSH CLI works on all
  three generations, but on MSA 2050 the `set cli-parameters` command needs a
  `standard` role, and old MSA 2040 firmware needs `manage`; a read-only
  `monitor` user may not be able to switch the CLI to XML output.
- **Read-only first: yes, read-only only in this item.** The driver sends a
  fixed allowlist of `show` commands. It never sends `set`, `create`,
  `delete`, `restart`, `fail`, `unfail`, or any other write command.
- **Storage scope: inventory and monitoring only.** Storage is not a
  network-change target in this item. Volume deletion, pool/disk-group
  changes, host mapping changes, controller failover/restart, and firmware
  updates can cause data loss or an outage. Netcomply has no reliable inverse
  for those actions. Writes need an explicit PRD change and storage-specific
  safety design (snapshots/backup proof, protection rules, approval evidence).

### Device identity and import mapping

- Vendor `hpe`, platform `msa`, device type `storage`, role `storage`
  (the `storage` role already exists), transport HTTPS port 443.
- NetBox import adds `device_kind=storage` and reads role `storage`. Map only
  HPE/HP MSA 2040, 2050, and 2060 array models to `hpe`/`msa`/`storage`.
  D2700/D3610 expansion enclosures and other storage models are listed as
  unsupported; they have no standalone management IP or driver. Enclosure
  data is read from the parent array through its controller.
- Frontend: add `HPE MSA (XML API)` platform option, force device type
  `storage` and HTTPS, add the Storage option to the NetBox import selector,
  and add the HPE vendor filter (already present).

### API calls used

```text
GET  https://<host>/api/login
     Authorization: Basic base64(user:password)
     If firmware rejects Basic login, use:
     GET /api/login/<sha256(user + "_" + password)>
     If old MSA 2040 firmware rejects both, use the legacy:
     GET /api/login/<md5(user + "_" + password)>
     Header: dataType: ipa (XML). Never use plain HTTP.
     Response contains the session key; keep it in memory only.

GET  https://<host>/api/show/system
     System name, vendor, product ID/model, midplane serial number, health,
     health reason, enclosure count, controller status.
GET  https://<host>/api/show/controllers
     Controller A/B status, serial, hardware/firmware versions, WWNN, IP,
     disk/pool counts.
GET  https://<host>/api/show/enclosures
     Enclosure IDs, vendor/model/serial, health, and enclosure status.
GET  https://<host>/api/show/pools
     Pool name, serial, total/available capacity, health, disk and volume
     counts.
GET  https://<host>/api/show/volumes
     Volume name, pool, size, health/status.
GET  https://<host>/api/show/disks
     Disk enclosure/slot ID, model, serial, size, usage, health/status.
     Send sessionKey: <key> and dataType: ipa on each show request.
```

### Reads

- `device.get_facts` (existing name, LOW): system name, model/product ID,
  midplane serial number, controller firmware version, vendor `hpe`, platform
  `msa`.
- `storage.get_health` (new, LOW, permission `storage.get_health`): system
  health and reason, controller A/B status, enclosure health, pool usage,
  disk health summary (total/failed/degraded), and volume health summary.
- `storage.list_pools` (new, LOW): pool name, total/available capacity,
  health, disk-group and volume counts.
- `storage.list_volumes` (new, LOW): volume name, pool, size, health/status.
- `storage.list_disks` (new, LOW): disk ID, enclosure/slot, model, serial,
  size, usage, health/status.

Capabilities are added to the capability catalog with platform `msa` only.
Permissions are added to `ALL_PERMISSIONS` and read roles; viewer and
operator get storage reads with no write permission.

### Transport, auth, TLS, and errors

- Credential profile holds a local MSA user name and password. Use a
  dedicated `monitor`-role user with CLI/WBI API access. Never use the
  default `manage`/`!manage` account. Never log the password, login hash, or
  session key.
- HTTPS only. Verification defaults off for self-signed array certificates
  with SHA-256 TOFU pinning through the existing host-key policy (same
  pattern as FortiOS/iLO). `NETCOMPLY_MSA_VERIFY_TLS=true` or
  `NETCOMPLY_MSA_CA_BUNDLE` enforces PKI verification. Timeout:
  `NETCOMPLY_MSA_TIMEOUT_SECONDS` (default 30).
- Error mapping: timeout -> `CommandTimeoutError`; TLS or connection failure
  -> `DeviceUnreachableError`; login 401/403 -> `AuthenticationFailedError`;
  rejected show command -> `CommandRejected`; malformed/non-XML response ->
  `ParsingFailedError`.
- Parse XML with a parser inside the driver module. Never use the LLM
  as parser. Bound rows and sizes (cap disks/volumes and response length) so a
  large array cannot exhaust memory.
- Driver closes the session best effort at `close()`. One read task opens a
  connection, runs its allowlisted `show` calls, and closes it.

### Writes

No write capabilities. `storage.get_health`, `storage.list_pools`,
`storage.list_volumes`, and `storage.list_disks` are all `observe` / read /
LOW. Any future storage write needs a new PRD scope and a reliable inverse or
an explicit no-rollback warning in the approval UI.

### Tests and docs at implementation

- Unit tests with sanitized XML fixtures for MSA 2040, 2050, and 2060 login and
  read responses; failure paths for timeout, stale/expired session key (retry
  login once), auth failure, bad XML, and missing fields.
- Integration tests through the driver factory and mock transport: device
  create, facts, health, pools/volumes/disks reads, NetBox storage preview and
  confirm, permission checks, and proof that no write API path is called.
- Update `DEVICE_DRIVERS.md` (new section), `CAPABILITIES.md` support matrix,
  `SECURITY.md` auth/TLS notes, `TESTING.md`, `PRD.md` scope note,
  `STATES.md`, `API.md`, and `.env.example`.

## Item 4 scope plan (researched 2026-12-20)

Research sources: MikroTik RouterOS Manual (API, REST API, SSH, Services,
Scripting, Resource, Health, Identity, RouterBOARD, and the CCR1016-12G
hardware page), librouteros documentation, and the MikroTik Python 3 API
example.

### Scope answers

- **Management path: SSH CLI, not the RouterOS binary API or REST API.**
  - SSH works on RouterOS v6.46+ and v7. The CCR-1016 supports v7 and may
    still run v6.46, so SSH is the common path. SSH is enabled by default on
    port 22 and is encrypted by default. It reuses the Scrapli `asyncssh`
    transport, the credential profile, and the SSH host-key TOFU policy.
    RouterOS has no enable/privilege mode, so the `enable_secret` field is
    unused.
  - The binary API is off by default (`/ip service enable api`, port 8728).
    From RouterOS 6.43 the plain login sends the password as text, so port
    8728 exposes credentials on the wire. `api-ssl` on port 8729 needs a
    certificate installed on the router; without one the service offers only
    anonymous Diffie-Hellman ciphers that current TLS clients reject. Its
    structured records are useful, but the secure default is weaker than SSH.
  - The REST API is a JSON wrapper around the binary API. It exists only on
    RouterOS v7 over the web server (`www` on port 80, or `www-ssl` on port
    443 with a certificate). It cannot cover RouterOS v6 devices.
  - The binary API and REST API can be added later as optional transports if
    a device needs them. This item uses SSH only.
- **Role: keep `edge` and `core`.** Both already exist in `DeviceRole`
  (`STATES.md` §4a). No new role and no migration are needed. NetBox role
  `router` maps to `edge` by default; the operator can edit it to `core`.
- **Safe read capabilities:** device facts, interfaces with live state,
  system resources, hardware health sensors when present, routing table, ARP
  table, discovered neighbors, interface error counters, and config export
  with secrets masked. All are OBSERVE/read/LOW and need no approval.
- **Write scope: interface writes only.** `interface.shutdown` (disable),
  `interface.no_shutdown` (enable), and `interface.set_description` (comment)
  on the standard path. Routing, firewall/filter/NAT, addresses, bridge/VLAN,
  DHCP, users, SNMP, NTP/DNS, queues, reboot, firmware, config import, and
  file operations stay out of scope. RouterOS has no candidate config; every
  change applies immediately, so the approval, pre-check, lock, verify, and
  rollback flow matters more, not less.

### Device identity and import mapping

- Vendor `mikrotik`, platform `routeros`, device type `router` (exists),
  role `edge` or `core` (exists), transport SSH port 22.
- NetBox import adds `device_kind=router`. It reads role `router` and maps
  manufacturer MikroTik plus a RouterOS/CCR model to
  `mikrotik`/`routeros`/`router`/SSH 22. Other router vendors stay
  unsupported. The 3 CCR-1016 rows currently have no primary IP in NetBox,
  so the preview reports them as unsupported until NetBox has a primary IP.
- Frontend: add a MikroTik vendor option and a
  "MikroTik RouterOS (SSH)" platform option, force transport SSH, and add the
  Router option to the NetBox import selector.

### SSH commands used

```text
/system identity print                    name
/system resource print                    version, uptime, cpu, cpu-count,
                                          cpu-frequency, cpu-load, free-memory,
                                          total-memory, free-hdd-space,
                                          total-hdd-space, architecture-name,
                                          board-name, platform
/system routerboard print                 model, serial-number, firmware-type,
                                          current-firmware, upgrade-firmware
                                          (fails or returns nothing on x86/CHR)
/interface print as-value                 name, type, actual-mtu, l2mtu,
                                          mac-address, running, disabled, comment
/interface ethernet monitor <name> once as-value
                                          status, speed, duplex (ethernet ports)
/interface print stats as-value           rx/tx byte and error counters
                                          (v7: /interface ethernet print stats)
/system health print as-value             name, value, type (sensors only;
                                          empty on models without sensors)
/ip route print as-value                  dst-address, gateway, distance,
                                          active/static/dynamic flags, comment
/ip arp print as-value                    address, mac-address, interface,
                                          dynamic/complete
/ip neighbor print as-value               interface, address, mac-address,
                                          identity, platform, version
/export                                   configuration export without secrets
```

- Use `print as-value` to get deterministic `key=value` records. Field names
  and some menus differ between v6 and v7, so each parser accepts the known
  v6 and v7 keys. Never send `/export show-sensitive`. Bound output size and
  row counts.
- Do not run interactive commands such as `monitor` without `once`, and do not
  send `terminal` or file commands that change router state.

### Reads

Existing capabilities, with `routeros` added to supported platforms:

- `device.get_facts` (LOW): name, RouterOS version, board/model, serial,
  architecture, and uptime.
- `interface.list`, `interface.get` (LOW): name, type, admin state from
  `disabled`, oper state from `running`, MTU, L2 MTU, MAC address, description
  from `comment`, and ethernet speed/duplex where available.
- `system.get_resources` (LOW): CPU load, memory used/free/total, disk space,
  uptime, and version.
- `system.get_environment` (LOW): `/system health print` sensors
  (temperature, voltage, current, fan speed, power). A model with no sensors
  returns an empty list, not an error.
- `routing.get_routes` (LOW): destination, gateway, distance, active/static/
  dynamic flags, and comment.
- `arp.list` (LOW): IP, MAC, interface, and dynamic/complete flags.
- `neighbor.list` (LOW): LLDP, MNDP, and CDP neighbors from `/ip neighbor`.
- `interface.errors` (LOW): per-interface error counters.
- `device.get_config`, `config.backup` (LOW): `/export` output with secrets
  masked through the existing redaction path. Never request sensitive values.
- `config.diff` and `config.save` are not supported: RouterOS has one
  configuration and saves changes immediately.
- `cli.show` and `cli.diagnostic` are not in this item. Add them later only
  with a fixed RouterOS allow-list.

### Transport, auth, host key, and errors

- SSH only, port 22 by default. One connection per task; close it after the
  reads or writes. Username and password come from the credential profile; use
  a dedicated RouterOS user. Read-only tasks can use a read-only group; writes
  need a group with `write` and `test` policy. Never log passwords.
- Host-key pinning uses the existing SSH host-key TOFU policy
  (`get_scrapli_host_key`). A changed host key follows the existing trust and
  error rules.
- Timeouts reuse `NETCOMPLY_SSH_CONNECT_TIMEOUT_SECONDS` and
  `NETCOMPLY_SSH_COMMAND_TIMEOUT_SECONDS`. Add a RouterOS setting only if a
  command needs a different limit.
- Error mapping: auth failure -> `AUTHENTICATION_FAILED`; timeout ->
  `COMMAND_TIMEOUT`; unreachable or TLS/host-key failure -> `DEVICE_UNREACHABLE`;
  output with `failure:`, `bad command`, `syntax error`, or `no such item` ->
  `COMMAND_REJECTED`; missing or unexpected output -> `PARSING_FAILED`. Error
  text is redacted with `redact_text`.
- Parsing is deterministic code inside the driver. No LLM as parser.

### Write plan

Capabilities: existing `interface.shutdown` (MEDIUM), `interface.no_shutdown`
(MEDIUM), and `interface.set_description` (LOW), each approval-required, with
`routeros` added to supported platforms. Parameter models stay unchanged
(`InterfaceShutdownParams`, `InterfaceNoShutdownParams`,
`InterfaceSetDescriptionParams`).

1. Standard path: plan with current state and rollback metadata -> human
   approval -> fresh pre-check -> device write lock -> apply -> verify ->
   audit.
2. Pre-check reads the interface by exact name. A missing interface or a
   protected device blocks at planning. `interface.shutdown` hard-blocks
   interfaces that hold the device management IP (from `/ip address print`)
   and the outgoing interface of the default route. Already-disabled or
   already-enabled targets return NO_CHANGE.
3. Apply sends `/interface set <name> disabled=yes|no` or
   `/interface set <name> comment="<text>"`. The interface name must match
   the pre-check result and is quoted with RouterOS rules; description text
   uses the existing parameter pattern.
4. Verification re-reads the interface and checks the `disabled` flag or the
   `comment` value.
5. Rollback metadata uses the inverse capability: `interface.no_shutdown` for
   shutdown, `interface.shutdown` for no_shutdown, and
   `interface.set_description` with the old comment. If the old comment was
   empty, the plan reports that there is no reliable inverse and the approval
   screen says so; it never fakes rollback.
6. RouterOS has no config commit step. A rejected or failed command marks the
   item failed and verification does not claim success.

### Tests and docs at implementation

- Unit fixtures with sanitized RouterOS v6 and v7 output for each read and
  write. Failure paths: timeout, auth failure, bad command, bad or missing
  output, empty health sensors, partial rows, and host-key behavior.
- Integration tests through the driver factory and the transport mock layer:
  device create, facts and reads, interface write flow, safety blocks,
  protected-device block, NetBox `device_kind=router` preview and confirm,
  permission checks, and audit events.
- Docs: `DEVICE_DRIVERS.md` §25k, `CAPABILITIES.md` support matrix,
  `SECURITY.md` auth and host-key notes, `TESTING.md`, `PRD.md` scope note,
  `STATES.md`, `API.md`, and `.env.example` only if new settings are added.

## Item 5 scope plan (researched 2026-12-21)

Research sources: Hikvision ISAPI developer guide, network-camera user manual,
and network security hardening guide; Dahua HTTP API 3.26/3.35, Dahua product
security white paper, and community Dahua client notes (`rroller/dahua`).

### Scope answers

- **Management path: vendor native HTTPS APIs, not ONVIF or RTSP.**
  - Hikvision cameras expose ISAPI under `/ISAPI/` on their HTTPS port
    (default 443). The core identity and status endpoints use XML. A dedicated
    Viewer/Operator account can read resources it is granted.
  - Dahua cameras expose the classic CGI HTTP API under `/cgi-bin/` on HTTPS
    port 443. Responses are `text/plain` `key=value` lines. Digest auth is
    the current documented mechanism; older firmware also allowed Basic, but
    this driver does not use Basic.
  - ONVIF is a common standard but is off by default on many cameras and
    needs WS-Security and media-profile setup. ISAPI and Dahua CGI are the
    native management APIs and give richer health and storage data. ONVIF can
    be added later only if a device needs it.
  - Never use HTTP, RTSP, snapshot download, or video/audio streaming. This
    driver reads metadata only and never pulls images or recordings.
- **Scope: read-only monitoring only.** Add physical security cameras to the
  PRD as read-only inventory and health devices. No camera write capability is
  in item 5. Camera writes can affect privacy, recording, or physical security
  and need a separate PRD decision, explicit safety rules, and a reliable
  inverse. Reboot, firmware update, privacy masks, lens/PTZ control, stream or
  recording changes, and user management stay unsupported.
- **Device identity: new `camera` type and role.** Add `device_type=camera`
  and predefined `role=camera` (migration `0027_device_role_camera`). The
  current roles have no suitable camera value. Vendors are `hikvision` and
  `dahua`; platforms are `isapi` and `dahua`.
- **Collection:** cameras support `device.get_facts`; collection saves facts
  only. The interface stage skips platforms that do not support
  `interface.list`; do not invent a fake switch interface list.

### Reads

All reads are OBSERVE/read/LOW, need no approval, and use bounded row counts
and response sizes. Absent or model-specific fields stay null or empty, not
errors.

- `device.get_facts` (LOW): model, serial number, hardware version, firmware
  version and build date, MAC address, device name. Hikvision:
  `GET /ISAPI/System/deviceInfo`. Dahua: `GET /cgi-bin/magicBox.cgi` actions
  `getSystemInfoNew` (fallback `getSystemInfo`), `getDeviceType`,
  `getSerialNo`, `getSoftwareVersion`, `getHardwareVersion`, and
  `getMachineName`.
- `camera.get_health` (LOW): reachability, uptime, current device time, CPU
  and memory use where firmware reports them, and storage health summary
  (device count and problem count). Hikvision:
  `GET /ISAPI/System/status` plus an optional health read of
  `/ISAPI/Smart/storageDetection` when the firmware returns it. Dahua:
  `GET /cgi-bin/global.cgi?action=getCurrentTime` and
  `/cgi-bin/magicBox.cgi?action=getSystemInfoNew`; uptime/CPU/memory stay null
  when the firmware does not expose them. Clock drift can be computed against
  `current_time`.
- `camera.list_streams` (LOW): configured video stream channels with channel
  ID, channel name, enabled state, resolution, codec, frame rate, and
  bitrate where present. Hikvision: `GET /ISAPI/Streaming/channels`.
  Dahua: `GET /cgi-bin/configManager.cgi?action=getConfig&name=Encode`
  (channel index 0 is channel 1). This is stream configuration, not proof of
  a live video stream.
- `camera.list_storage` (LOW): storage devices (SD card, HDD, NAS) with
  name, type, status, capacity, used/free bytes, and health where supplied.
  Hikvision: `GET /ISAPI/ContentMgmt/Storage` (HDD/SD/NAS list). Dahua:
  `GET /cgi-bin/storageDevice.cgi?action=getDeviceAllInfo`. A camera with no
  storage returns an empty list.
- No `device.get_config`, `config.backup`, `config.diff`, `cli.show`,
  `interface.list`, or write capabilities on `isapi`/`dahua` in this item.

### Transport, auth, TLS, and errors

- HTTPS only, default port 443, registered for transport `https`. Credential
  profile username/password uses HTTP Digest auth (`httpx.DigestAuth`). A
  missing user name fails before connecting. Never log credentials or Digest
  headers.
- Use a dedicated read-only camera account: a Hikvision Viewer/Operator user
  with permission for the read endpoints, or a Dahua `user`-group account with
  System Info and the needed read permissions. Some Dahua read endpoints
  (for example `configManager`) can return 403 for a restricted user; document
  the needed permissions and show a clear permission error. Never retry a
  failed 401, to avoid camera account/source-IP lockout. Hikvision and Dahua
  both lock out accounts after repeated failed logins by default.
- One HTTP client per task; close it after the read. Request timeout and
  response size are bounded (for example 30 seconds and 2 MB). Cap stream rows
  (64) and storage rows (32).
- TLS: self-signed camera certificates are common. Default is TOFU pinning of
  the SHA-256 X.509 certificate fingerprint through the existing
  `device_host_keys` policy (`get_tls_host_key`), with optional CA-bundle or
  `verify=true` PKI verification. Settings:
  `NETCOMPLY_HIKVISION_VERIFY_TLS`/`CA_BUNDLE`/`TIMEOUT_SECONDS` and
  `NETCOMPLY_DAHUA_VERIFY_TLS`/`CA_BUNDLE`/`TIMEOUT_SECONDS`.
- Error mapping: timeout -> `COMMAND_TIMEOUT`; TLS, DNS, or connection
  failure -> `DEVICE_UNREACHABLE`; 401 -> `AUTHENTICATION_FAILED`; 403 or
  unsupported/disabled endpoint (404/501) -> `COMMAND_REJECTED` with a clear,
  secret-free message; malformed, empty, non-XML/key=value, or oversized
  response -> `PARSING_FAILED`.
- Parsing is deterministic inside the driver. Hikvision XML uses a safe parser
  such as `defusedxml`; Dahua parses `key=value` lines with explicit field
  names. Never use an LLM as parser and never pass raw camera text as an
  instruction.

### NetBox and frontend mapping

- Add NetBox import `device_kind=camera`. It reads role `camera` and maps
  manufacturer Hikvision with a DS-2CD model to
  `hikvision`/`isapi`/`camera`/`camera`/HTTPS 443, and manufacturer Dahua with
  role `camera` to `dahua`/`dahua`/`camera`/`camera`/HTTPS 443. Other vendors,
  Hikvision models that are not DS-2CD (for example NVRs), and rows without a
  management IP stay `unsupported`. Never guess from a hostname.
- Frontend: add Camera device type, `camera` role, Hikvision ISAPI (HTTPS) and
  Dahua HTTP API (HTTPS) platform options, force HTTPS transport, and add the
  Cameras option to the NetBox import selector.
- Capability permissions `camera.get_health`, `camera.list_streams`, and
  `camera.list_storage` are added to `ALL_PERMISSIONS` and read roles
  (viewer/operator/engineer/approver) with no write permission.

### Tests and docs at implementation

- Unit fixtures with sanitized Hikvision XML and Dahua key=value responses for
  each read, including a camera with no storage, a partial stream list, and
  model-specific missing fields. Failure paths: Digest 401 (no retry),
  403 permission error, 404/501 unsupported endpoint, timeout, TLS failure,
  bad or oversized response, missing fields, and row caps.
- Integration tests through the driver factory and mock HTTP transport:
  device create for both vendors, facts/health/streams/storage reads, proof
  that no POST/PUT/DELETE/write path and no video/snapshot path is called,
  NetBox `device_kind=camera` preview/confirm, permission checks, and audit
  events.
- Docs: `DEVICE_DRIVERS.md` §25l (Hikvision ISAPI and Dahua CGI),
  `CAPABILITIES.md` support matrix, `SECURITY.md` auth/TLS/lockout/privacy
  notes, `TESTING.md`, `PRD.md` scope note, `STATES.md`, `DATA_MODEL.md`,
  `API.md`, and `.env.example`.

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
- 2026-12-19: Item 3 (HPE MSA) scope plan written after researching MSA
  2040/2050/2060 interfaces. Decision: read-only inventory/monitoring over the
  HTTPS XML API on port 443 with a `monitor` user; no storage writes in this
  item; MSA 2040/2050/2060 arrays only, D2700/D3610 enclosures unsupported.
  Coding has not started.
- 2026-12-20: Item 4 (MikroTik RouterOS) scope plan written after researching
  RouterOS SSH, binary API, and REST API across v6 and v7. Decision: SSH CLI
  on port 22, keep the existing `edge`/`core` roles, read-only reads first,
  and only interface shutdown/no-shutdown/description writes on the standard
  approval path; NetBox `device_kind=router` maps MikroTik to
  `mikrotik`/`routeros`/`router`/SSH 22. Coding has not started.
- 2026-12-19: Item 3 implemented: HPE MSA driver (`app/devices/hpe_msa/`),
  platform `hpe`/`msa`, device type and role `storage`, `device.get_facts`
  extended to `msa`, read-only capabilities `storage.get_health`,
  `storage.list_pools`, `storage.list_volumes`, `storage.list_disks` with
  permissions for viewer/operator/engineer/approver, NetBox `device_kind=storage`
  import mapping (HPE MSA 2040/2050/2060 -> hpe/msa/storage/https 443; D2700/D3610
  enclosures and other storage unsupported), frontend platform/storage import
  options, unit and integration tests, docs, `.env.example`. Checks passed:
  Ruff, mypy, unit tests (75 passed), frontend typecheck and Vitest (1 passed),
  and integration tests `test_hpe_msa_ops.py` + `test_netbox_inventory_import.py`
  (17 passed). Remaining: live lab validation against a real MSA array.
- 2026-12-20: Item 4 implemented: MikroTik RouterOS SSH driver
  (`app/devices/mikrotik_routeros/`), vendor `mikrotik` / platform `routeros` /
  device type `router` with existing `edge`/`core` roles, read capabilities
  (facts, interfaces, resources, environment sensors, routes, ARP, neighbors,
  interface errors, config export/backup), approval-gated interface writes
  (`interface.shutdown`, `interface.no_shutdown`, `interface.set_description`)
  with management-IP/default-route and protected-device blocks, NO_CHANGE
  states, and description rollback only when the old comment is non-empty,
  NetBox `device_kind=router` import mapping (MikroTik RouterOS/CCR ->
  mikrotik/routeros/router/edge/SSH 22; other routers and missing-IP rows
  unsupported), frontend form/import selector/approval Rollback column, unit
  and integration tests, and docs. Remaining before closing item 4: live lab
  validation against a real CCR-1016.
- 2026-12-20: Item 4 integration tests run against the test Postgres
  (`netcomply_test` in the local `netcomply-db-1` container after starting
  Docker Desktop): `tests/integration/test_mikrotik_routeros_ops.py` and
  `tests/integration/test_netbox_inventory_import.py` passed (21 passed).
  Fixed two test-only issues found on the first run: the viewer check now
  asserts the real default viewer permission (`device.read`, no
  `task.create`) because `interface.list` is for operator and above, and the
  NetBox router test now uses distinct IPs (`10.250.9.10/.11`) so it does not
  collide with the existing partial-import test rows. Live lab validation
  against a real CCR-1016 is still pending.
- 2026-12-21: Item 5 (Hikvision and Dahua cameras) scope plan written after
  researching Hikvision ISAPI and Dahua CGI HTTP APIs, auth, TLS, storage,
  streams, and lockout behavior. Decision: native HTTPS APIs with Digest auth,
  new `camera` role/device type, read-only facts/health/streams/storage only,
  no camera writes or video/audio access in this item, and NetBox
  `device_kind=camera` mapping. Coding has not started.
- 2026-12-21: Item 4 follow-ups implemented: IPv6 address/route/neighbor
  reads and IPv6 management/default-route protection; shutdown blocks for
  WireGuard, PPPoE, LTE, GRE, EoIP, VXLAN, VRRP, IPIP, L2TP, SSTP, OpenVPN,
  and PPTP interfaces; `shutdown_block_reason` persisted in interface state
  and history (migration `0026_iface_block_reason`) and shown in observations,
  planning before-state, and UI; RouterOS export redaction patterns; new
  read-only capabilities (`ip.address.list`, `firewall.filter.list`,
  `firewall.nat.list`, `dhcp.get_bindings`, `bridge.host.list`,
  `vpn.ipsec.list`, `system.get_services`); fixed allow-listed `cli.show`;
  lighter interface-error reads; redacted per-sweep export snapshots and
  `config.drift`. Unit, security, CLI policy, and RouterOS integration tests
  passed; live lab validation against a real CCR-1016 is still pending.
- 2026-12-21: Item 5 implemented (read-only): `HikvisionIsapiDriver`
  (`app/devices/hikvision/driver.py`) and `DahuaCgiDriver`
  (`app/devices/dahua/driver.py`) with HTTP Digest over HTTPS, TLS TOFU/CA
  settings, bounded XML/key=value parsers, Digest lockout-safe 401 handling,
  and GET-only metadata reads; vendor/platform `hikvision`/`isapi` and
  `dahua`/`dahua`, device type and role `camera`, migration
  `0027_device_role_camera`, `device.get_facts` plus `camera.get_health`,
  `camera.list_streams`, `camera.list_storage` capabilities and read
  permissions, collector interface-stage skip for platforms without
  `interface.list`; NetBox `device_kind=camera` mapping (Hikvision DS-2CD and
  Dahua to camera/HTTPS 443; non-DS-2CD Hikvision, other camera vendors, and
  missing-IP rows unsupported); frontend camera role/platform/form options,
  import selector entry, and task result rendering; unit and integration
  tests, docs, `.env.example`. Checks passed: camera and NetBox unit tests
  (60 passed), full backend unit suite, Ruff and mypy on changed files,
  camera integration test and NetBox camera preview/confirm integration test
  against test Postgres with migration 0027 applied, frontend typecheck and
  Vitest (68 passed). Remaining: live lab validation against real Hikvision
  and Dahua cameras.
- 2026-12-22: Camera/NVR follow-ups implemented: shared `CameraRequestGuard`
  (per-host concurrency, transient-only retry, 401 cooldown, no retry on
  401/403); deterministic `evaluate_camera_checks` and stored
  `camera_observations`; read-only Hikvision/Dahua NVR subclasses with `nvr`
  role/platform/device type; expanded Hikvision camera family and NVR NetBox
  import; `camera_links` and `/devices/{id}/impact` with order-independent
  link resolution; scheduled camera/NVR sweeps filtered by role/site and
  optional `/collection/run` filters; `camera.get_checks` plus unread/unsupported
  reporting in observations, checks, task results, and frontend; migration
  `0028_camera_monitoring`; docs, `.env.example`, and lab checklist. Checks
  passed: backend unit suite (654 passed), focused camera/NetBox/scheduler
  tests, integration camera/NetBox tests with migration 0028 (19 passed),
  Ruff and mypy on changed files, frontend typecheck and Vitest (68 passed).
  Live lab validation against real Hikvision/Dahua cameras and NVRs is
  **blocked**: no lab devices or credentials are available. The checklist is
  in `DEVICE_DRIVERS.md` §25l; do not claim live validation until it is done.

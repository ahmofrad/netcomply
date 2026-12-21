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

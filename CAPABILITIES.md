# Netcomply Capability Catalog

## 1. Purpose

Capabilities are the controlled operations Netcomply knows how to perform.

They form the contract between:

```text
AI intent
    ↓
Netcomply control plane
    ↓
Device drivers
```

The AI requests a capability. Netcomply validates it. A device driver implements it.

The AI should not need to know Cisco CLI syntax, FortiGate API routes, Junos RPC structure, or platform-specific command sequences.

---

## 2. Capability Design Goals

A capability should be:

- vendor-neutral where practical,
- strongly typed,
- explicit about whether it reads or writes,
- explicit about risk,
- independently authorized,
- safely idempotent when possible,
- testable,
- verifiable,
- auditable,
- implementable by multiple device drivers.

---

## 3. Capability Categories

Recommended namespaces:

```text
device.*
interface.*
vlan.*
config.*
routing.*
neighbor.*
security.*
system.*
cli.*
```

v0.1 focuses on:

```text
device.*
interface.*
config.*
cli.show
```

---

## 4. Capability Metadata

Every capability definition should include:

```yaml
name:
version:
description:

operation_type:
  observe | plan | change | verify

access:
  read | write

risk:
  low | medium | high | critical

parameters:

output_schema:

supported_resource_types:

prechecks:

verification:

idempotency:

rollback:

approval_policy:

audit_fields:
```

---

## 5. Capability Registration

Capabilities should be registered in application code or configuration.

Example conceptual definition:

```python
Capability(
    name="interface.shutdown",
    version="1.0",
    access="write",
    risk="medium",
    parameters=ShutdownInterfaceParams,
    result=InterfaceChangeResult,
    approval_required=True,
)
```

Unknown capabilities must never execute.

### Administrator metadata overrides

**Settings → Capabilities** exposes the registered catalog and permits admins
with `capability.manage` to customize only a capability's description and base
risk. Access, permission, supported platforms, parameter schema, version,
operation type, approval requirements, and executable behavior remain defined
in code. This page is not an arbitrary operation editor and cannot enable or
disable execution.

Overrides are stored sparsely in `capability_metadata_overrides` and apply to
catalog display and new plans only. Per-item planning risk combines effective
base risk with deterministic interface/topology/protected-resource escalation.
Persisted task, plan, approval, execution, and audit records are not rewritten.
Custom descriptions remain presentation data and are not added to AI prompts;
auto-approval policy continues to use code-defined risk. Per-row and global
restore actions remove the overrides. See DATA_MODEL.md §29 and SECURITY.md §4.4a.

---

## 6. Initial v0.1 Capability Set

### 6.1 `device.get_facts`

Purpose:

Retrieve normalized device identity and software information.

Type:

```text
OBSERVE / READ
```

Parameters:

```json
{}
```

Normalized output:

```json
{
  "hostname": "SW-HQ-01",
  "vendor": "cisco",
  "platform": "iosxe",
  "model": "C9200L-48P-4G",
  "serial_number": "ABC123",
  "os_version": "17.x",
  "uptime_seconds": 1234567
}
```

Risk:

```text
LOW
```

Verification:

Not applicable.

Authorization:

Read-capable user.

---

### 6.2 `device.get_config`

Purpose:

Retrieve configuration.

Type:

```text
OBSERVE / READ
```

Parameters may include:

```json
{
  "section": null
}
```

Security requirements:

- sensitive configuration values must be redacted before display or AI processing,
- access may require stronger permission than ordinary device facts.

---

### 6.3 `config.backup`

Purpose:

Capture a configuration snapshot.

Type:

```text
OBSERVE / READ
```

Inputs:

```json
{
  "config_type": "running"
}
```

Output should include:

```text
snapshot_id
captured_at
config_hash
storage_reference
```

Netcomply should prefer storing backup content in controlled storage rather than embedding large config text in audit events.

---

### 6.4 `interface.list`

Purpose:

List normalized interfaces.

Type:

```text
OBSERVE / READ
```

Optional filters:

```json
{
  "admin_status": null,
  "oper_status": null,
  "mode": null,
  "vlan": null,
  "name_pattern": null
}
```

Output:

```json
[
  {
    "name": "GigabitEthernet1/0/1",
    "short_name": "Gi1/0/1",
    "description": "AP-01",
    "admin_status": "up",
    "oper_status": "up",
    "mode": "access",
    "access_vlan": 120,
    "is_uplink": false,
    "is_port_channel_member": false
  }
]
```

Risk:

```text
LOW
```

---

### 6.5 `interface.get`

Purpose:

Return detailed information for one interface.

Inputs:

```json
{
  "interface": "Gi1/0/15"
}
```

Normalized output may include:

```text
name
description
admin_status
oper_status
mode
access_vlan
native_vlan
speed
duplex
mac_count
last_link_change
input_errors
output_errors
crc_errors
port_channel
neighbor
```

Not all fields will be available on every platform.

Unavailable fields should be `null` rather than invented.

---

### 6.6 `interface.shutdown`

Purpose:

Administratively disable an interface.

Type:

```text
CHANGE / WRITE
```

Inputs:

```json
{
  "interface": "Gi1/0/15"
}
```

Default risk:

```text
MEDIUM
```

Risk may be elevated for:

- uplinks,
- core devices,
- trunk links,
- port-channel members,
- management interfaces,
- interfaces with network neighbors,
- interfaces carrying critical services.

Required pre-checks:

1. device reachable,
2. interface exists,
3. interface identifier resolves uniquely,
4. current admin state captured,
5. current operational state captured,
6. interface type identified,
7. trunk status identified where possible,
8. port-channel membership identified,
9. known neighbor/uplink status evaluated,
10. user authorized,
11. plan still fresh.

Default safety behavior (v0.1, decided):

If the interface is detected or suspected to be an uplink, trunk, port-channel member, management interface, or a protected interface (interface-level detection or a `protected` flag on the parent device, DATA_MODEL.md §9), the change item is marked `BLOCKED` (STATES.md §8) with the specific reason. **There is no override path in v0.1.** The operator must either remove the item from scope or correct the inventory protection metadata and replan. A future release may introduce a typed, separately-permissioned override mechanism after its own security review.

Detection heuristics combine: switchport mode (access vs trunk), port-channel membership, CDP/LLDP neighbor presence, interface description patterns, and explicit inventory metadata. Detection is best-effort; when evidence is inconclusive the conservative choice applies. Protected inventory flags exist precisely because discovery protocols can be disabled — they are the second layer, not a fallback.

Execution semantics:

If interface is already administratively down:

```text
NO_CHANGE
```

Verification:

```text
admin_status == down
```

Rollback metadata:

If Netcomply changed the interface from admin-up to admin-down:

```text
rollback = interface.no_shutdown
```

If it was already down, no rollback should be generated.

Audit data:

```text
device_id
interface
before_admin_status
after_admin_status
reason
requester
approver
```

---

### 6.7 `interface.no_shutdown`

Purpose:

Administratively enable an interface.

Type:

```text
CHANGE / WRITE
```

Risk:

```text
MEDIUM
```

Required pre-checks:

- interface exists,
- interface state captured,
- user authorized.

Additional future safety:

If bringing the interface up could create a loop or reconnect an unknown trunk, risk should be elevated.

Verification:

```text
admin_status == up
```

Note:

Operational status does not have to become `up`, because a disconnected access port can remain operationally down after `no shutdown`.

---

### 6.8 `interface.set_description`

Purpose:

Set interface description.

Type:

```text
CHANGE / WRITE
```

Parameters:

```json
{
  "interface": "Gi1/0/15",
  "description": "Printer-Office-3"
}
```

Risk:

```text
LOW
```

Validation:

- length,
- permitted characters,
- platform-specific restrictions.

Verification:

Normalized interface description equals requested description.

Rollback:

Restore previous description.

---

### 6.9 `cli.show`

Purpose:

Allow expert users to execute approved read-only diagnostic commands.

Type:

```text
OBSERVE / READ
```

Inputs:

```json
{
  "command": "show spanning-tree vlan 200"
}
```

Security:

This capability requires special validation. Do not assume commands are safe simply because they begin with `show`. Driver implementations validate the command against platform-specific policy. MikroTik RouterOS uses a fixed allow-list of read-only `/... print` commands in `cli_policy.py`; it never shares the Cisco common allow-list.

v0.1 policy (see SECURITY.md §11):

1. **Permission** — requires the explicit `cli.show` RBAC permission; not granted to Viewer/Operator by default.
2. **Allow-list** — only commands matching the allow-list below are accepted.
3. **No chaining/aliases** — reject `;`, `&&`, newlines, and alias tricks.
4. **No write/exfiltration modifiers** — reject `| redirect`, `| tee`, `| append` and any modifier targeting a URL or file path (`tftp://`, `ftp://`, `http://`, flash paths). Benign filters (`| include`, `| exclude`, `| begin`) may be allowed.
5. **Expensive commands** — `show tech-support` and equivalents are denied by default.
6. **Rate limits** — per-user and per-device.
7. **Audit** — every invocation is logged with the exact command, targets, and user.

Initial allow-list:

```text
show version
show interfaces
show interfaces status
show interfaces switchport
show ip interface brief
show vlan brief
show spanning-tree ...
show cdp neighbors ...
show lldp neighbors ...
show etherchannel summary
show mac address-table ...
show arp ...
```

Output:

Raw text plus optional parser output. Raw output is redacted per SECURITY.md §17 before display or AI use.

---

### 6.10 `interface.unused_ports`

Purpose:

Find access ports continuously down for at least `min_days`, based on
collected state history.

Type:

```text
OBSERVE / READ
```

Parameters:

```json
{
  "min_days": 30
}
```

Evidence honesty (PRD §25): results carry `evidence.coverage_days` and a
warning whenever Netcomply has watched the network for less than `min_days`.
The capability never claims more history than exists. Uplinks, trunks, and
port-channel members are excluded by definition.

Rollback/verification: not applicable (read-only).

## 7. Implemented Extended Catalog (v0.5–v0.7)

The registry (`backend/app/capabilities/registry.py`) is the executable source
of truth. These capabilities are implemented beyond the initial §6 set; all
writes follow the §8 contract (plan → approval → fresh pre-check → execute →
verify).

**Wave 1 reads (v0.5):** `neighbor.list`, `vlan.list`, `mac.list`, `arp.list`,
`spanningtree.list`, `system.get_resources`, `system.get_environment`,
`system.get_logs`, `system.get_inventory`, `stack.list`,
`interface.err_disabled`, `interface.get_power`, `routing.get_routes`,
`routing.get_neighbors`, `dhcp.get_bindings`, `redundancy.list`, `config.diff`
— all read / LOW / no approval.

`mac.list` accepts optional `mac_address`, `vlan`, and `interface` filters.
A full MAC address is normalized to twelve case-insensitive hexadecimal digits;
colon-separated, dash-separated, dotted Cisco, and unseparated 12-digit forms
are equivalent. Cisco table comparisons ignore separator style. Other malformed
or partial values remain invalid rather than becoming an unfiltered lookup.

**Wave 2 writes (v0.5):** `interface.set_vlan` (MEDIUM), `vlan.create`
(MEDIUM), `vlan.delete` (HIGH — blocked while member ports exist),
`config.save` (MEDIUM), `device.reload` (CRITICAL — scheduled-only,
cancellable; protected devices block).

**Wave 3 (v0.6):** reads `ntp.get`, `dns.get`, `syslog.get_servers`,
`snmp.get_community` (communities masked), `port_security.list`, `qos.list`;
writes `ntp.set_servers`, `dns.set_servers`, `syslog.set_servers` (MEDIUM),
`snmp.set_community` (HIGH), `interface.errdisable_recovery` (MEDIUM),
`port_security.set_max` (MEDIUM).

**Wave 4 (v0.7):**

| Capability | Access | Risk | Notes |
|---|---|---|---|
| `security.get_aaa` | read | LOW | TACACS+/RADIUS servers from running-config; shared keys never returned (only `key_configured`). |
| `span.list` | read | LOW | Hand parser — no ntc template for `show monitor session all`. |
| `dot1x.list` | read | LOW | Tabular `show authentication sessions` via ntc template. |
| `interface.get_transceiver` | read | LOW | DOM data; header lines pre-filtered before TextFSM. |
| `port_security.set` | write | MEDIUM | Enable/disable + maximum + violation mode; idempotency and verification via port-security readback. |
| `interface.set_speed_duplex` | write | MEDIUM | `auto` is not observable in normalized state: always re-applied, verification checks concrete values only. |
| `interface.clear_counters` | write | LOW | Exec-level clear (answers the `[confirm]` prompt); no config change. |
| `span.add` / `span.remove` | write | MEDIUM | Device-scope items; verified by re-reading monitor sessions. |

**Wave 5 (v0.8):**

| Capability | Access | Risk | Notes |
|---|---|---|---|
| `vtp.get` | read | LOW | VTP domain status via ntc template. |
| `etherchannel.list` | read | LOW | Bundles with per-member status flags. |
| `interface.set_voice_vlan` | write | MEDIUM | Set/remove voice VLAN; verified via interface config readback. |
| `interface.set_mode` | write | HIGH | Full blocking matrix: trunks, uplinks, port-channel members, protected devices block — including trunk→access (dropping tagged VLANs is disruptive). |
| `spanningtree.portfast` | write | MEDIUM | Full blocking matrix — portfast on a trunk/uplink is a loop risk. |
| `storm_control.set` | write | MEDIUM | Percent-level broadcast storm control; removal uses `no storm-control broadcast level` (bare form is rejected as incomplete). |
| `banner.set` | write | LOW | MOTD banner via interactive exchange; `#` rejected in text (CLI delimiter). |

**Wave 6 (v0.9):**

| Capability | Access | Risk | Notes |
|---|---|---|---|
| `acl.list` | read | LOW | IP ACLs with normalized entries (matches counters, log flags). |
| `vrf.list` | read | LOW | VRFs with RD, protocols, interfaces. |
| `license.get` | read | LOW | Smart Licensing registration/authorization status. |
| `interface.set_trunk_vlans` | write | HIGH | Exact allowed-VLAN set; REQUIRES a trunk port (access ports block). Verified via expanded-set config readback. |
| `cdp.set` | write | LOW | Per-interface CDP enable/disable. |
| `lldp.set` | write | LOW | Per-interface LLDP transmit+receive enable/disable. |

**Wave 7 (v0.10):**

| Capability | Access | Risk | Notes |
|---|---|---|---|
| `cli.diagnostic` | read | LOW | Recorded diagnostic session: 1–20 read-verb commands over one device connection. Read verbs only (show/ping/traceroute); config-mode entry, chaining, file/URL targets, and ALL pipe modifiers outside `{include, exclude, begin, count, section}` are rejected (§6.9 policy, applied per command). Hard-blocked on protected devices — no override. Every command + redacted output is persisted as a TaskResult and audited (`device.diagnostic_session`). Requires the explicit `cli.diagnostic` RBAC permission; not granted to Viewer/Operator by default. |
| `interface.summary` | read | LOW | One-shot interface health view: status + errors + description merged, sorted worst-first. `errors_only=true` filters to ports with errors. Answers "which ports look sick" / "any CRC errors" without a raw cli.show. |
| `system.get_clock` | read | LOW | Device clock, timezone, NTP sync status from `show clock detail` (hand parser — no ntc template). |

Config-line-backed writes (voice VLAN, portfast, storm control) verify via
`show running-config interface` readback because the normalized interface
model does not carry those fields. Port-security writes verify via the verbose
`show port-security interface <name>` read — the summary table omits quiet
ports and cannot confirm their state.

**Fortinet operational expansion (v0.11):**

- FortiOS reads added: `vdom.list`, `ha.status`, `firewall.session.list`, `firewall.policy.lookup`, `vpn.ipsec.list`, `firewall.vip.list`, `firewall.service.list`, plus `fortios` support on `system.get_resources`, `system.get_inventory`, `system.get_clock`, `system.get_logs`, `arp.list`, `routing.get_routes`, `routing.get_neighbors`. Multi-VDOM via `device.vdom` or `vdom` param (including `vdom="*"` read fan-out).
- FortiManager (`fortimanager`): `fortimanager.adom.list`, `fortimanager.device.list`, `fortimanager.package.list`, `firewall.policy.list`, `fortimanager.install.preview`.
- FortiAnalyzer (`fortianalyzer`): `fortianalyzer.device.list`, `fortianalyzer.logs.search`, `system.get_logs`.
- FortiWeb WAF (`fortiweb`): reads `waf.virtual_server.list`, `waf.server_pool.list`, `waf.policy.list`, `waf.cert.list`, `waf.logs.attack`, `waf.logs.traffic`, `waf.ip_list.list` plus `device.get_facts`, `interface.list`, `system.get_resources`, `system.get_inventory`, `system.get_clock`, `ha.status`, `config.backup`, `device.get_config`; writes `waf.server_pool.set_member_status`, `waf.ip_list.add`, `waf.ip_list.remove`, `waf.policy.set_status`.
- Cisco Routers (`device_type=router`), NX-OS (`nxos`), & ASA (`asa`): full normalized reads and safe writes mapped onto `CiscoIOSDriver` (routers), `CiscoNXOSDriver`, and `CiscoASADriver` with platform-aware `cli.show` / `cli.diagnostic` allow-lists in `cli_policy.py`.

**HPE ProLiant server expansion (item 2):**

- HPE iLO (`vendor=hpe`, `platform=ilo`, `device_type=server`, `role=server`, `transport=https`): reads `device.get_facts`, `interface.list`, `interface.get`, `system.get_health` (health, power state, BIOS/iLO firmware, power draw, power supplies, temperatures). Approval-gated writes: `server.power_on` (MEDIUM) and `server.power_off` (HIGH, graceful shutdown). Both writes block protected devices, verify power state after polling, and expose an inverse rollback capability. `server.power_restart` is intentionally not supported (no reliable rollback).

**HPE MSA storage expansion (item 3, read-only):**

- HPE MSA (`vendor=hpe`, `platform=msa`, `device_type=storage`, `role=storage`, `transport=https`): reads `device.get_facts`, `storage.get_health` (system health and reason, controllers, enclosures, pool usage, disk/volume health summaries), `storage.list_pools`, `storage.list_volumes`, `storage.list_disks`. All are OBSERVE/read/LOW with no approval. No storage writes are supported in this item; volume/pool/disk/controller changes need a future PRD change and a reliable inverse. The driver sends only a fixed allow-list of `show` commands over the HTTPS XML API and never sends write commands. Permissions `storage.get_health`, `storage.list_pools`, `storage.list_volumes`, and `storage.list_disks` are added to `ALL_PERMISSIONS` and to the viewer/operator/engineer/approver read roles with no write permission.

**Storage capabilities support matrix (platform `msa` only):**

| Capability | Access | Risk | Platforms |
|---|---|---|---|
| `storage.get_health` | read | LOW | `msa` |
| `storage.list_pools` | read | LOW | `msa` |
| `storage.list_volumes` | read | LOW | `msa` |
| `storage.list_disks` | read | LOW | `msa` |

No `storage.*` write capability is registered.

**MikroTik RouterOS expansion (item 4):**

- MikroTik RouterOS (`vendor=mikrotik`, `platform=routeros`,
  `device_type=router`, `role=edge` or `core`, `transport=ssh` port 22): reads
  `device.get_facts`, `interface.list`, `interface.get`,
  `system.get_resources`, `system.get_environment`, `routing.get_routes`,
  `arp.list`, `neighbor.list`, `interface.errors`, `device.get_config`,
  `config.backup`, `config.drift`, `ip.address.list`,
  `firewall.filter.list`, `firewall.nat.list`, `dhcp.get_bindings`,
  `bridge.host.list`, `vpn.ipsec.list`, `system.get_services`, and fixed
  allow-listed `cli.show`. All are OBSERVE/read/LOW with no approval. The
  driver uses fixed RouterOS CLI read commands and `print as-value` output;
  it never sends `/export show-sensitive`. RouterOS config backups are stored
  redacted, and collection stores one redacted export snapshot per sweep.
- Approval-gated writes: `interface.shutdown` (MEDIUM),
  `interface.no_shutdown` (MEDIUM), and `interface.set_description` (LOW).
  Shutdown hard-blocks the IPv4/IPv6 interface that holds the management IP,
  every IPv4/IPv6 default-route interface (recursive gateways, VRF or
  routing-table defaults, routing-mark routes, and default routing-rule
  interfaces), bridge, bridge-VLAN and bond member ports, bridge, bond, and
  VLAN logical interfaces, and WAN/tunnel interfaces (WireGuard, PPPoE, LTE,
  GRE, EoIP, VXLAN, VRRP, IPIP, L2TP, SSTP, OpenVPN, PPTP); if a default-route
  gateway cannot be resolved, every interface is blocked.
  Protected devices block all writes. Already
  in-state targets return NO_CHANGE. Description rollback is present only when
  the old comment is non-empty; an empty old comment reports no reliable
  inverse. No routing, firewall, bridge/VLAN, address, user, reboot, firmware,
  or file writes are supported.
- `cli.show` is supported on `routeros` with a fixed read-only allow-list;
  `cli.diagnostic`, `config.diff`, and `config.save` are not supported on
  `routeros`.

**RouterOS capabilities support matrix (platform `routeros` only):**

| Capability | Access | Risk | Platforms |
|---|---|---|---|
| `device.get_facts` | read | LOW | `routeros` (also other platforms) |
| `interface.list`, `interface.get` | read | LOW | `routeros` (also other platforms) |
| `system.get_resources` | read | LOW | `routeros` (also other platforms) |
| `system.get_environment` | read | LOW | `routeros` (also other platforms) |
| `routing.get_routes` | read | LOW | `routeros` (also other platforms) |
| `arp.list` | read | LOW | `routeros` (also other platforms) |
| `neighbor.list` | read | LOW | `routeros` (also other platforms) |
| `interface.errors` | read | LOW | `routeros` (also other platforms) |
| `device.get_config`, `config.backup` | read | LOW | `routeros` (also other platforms) |
| `ip.address.list`, `firewall.filter.list`, `firewall.nat.list` | read | LOW | `routeros` |
| `dhcp.get_bindings`, `bridge.host.list`, `vpn.ipsec.list` | read | LOW | `routeros` (also other platforms) |
| `system.get_services`, `config.drift` | read | LOW | `routeros` |
| `cli.show` | read | LOW | `routeros` (also other platforms; fixed allow-list) |
| `interface.shutdown`, `interface.no_shutdown` | write | MEDIUM | `routeros` (also other platforms) |
| `interface.set_description` | write | LOW | `routeros` (also other platforms) |

**Hikvision, Dahua, and optional ONVIF cameras and NVRs (read-only):**

- Cameras use Hikvision (`vendor=hikvision`, `platform=isapi`), Dahua (`vendor=dahua`, `platform=dahua`), or optional generic ONVIF (`vendor=generic`, `platform=onvif`) with `device_type=camera`, `role=camera` over HTTPS port 443. NVRs use Hikvision/Dahua read-only subclasses with `platform=nvr`, `device_type=nvr`, and `role=nvr`. ONVIF NetBox mapping is opt-in with `NETCOMPLY_CAMERA_ONVIF_IMPORT_ENABLED=true`.
- All camera and NVR platforms read `device.get_facts`, `camera.get_health`, `camera.list_streams`, and `camera.list_storage`. Hikvision/Dahua send GET metadata; ONVIF sends only fixed read-only SOAP POST actions (GetDeviceInformation, GetSystemDateAndTime, GetProfiles). All are OBSERVE/read/LOW with no approval, use HTTP Digest over HTTPS, TLS certificate TOFU pinning, and bounded parsers. They never fetch video, audio, snapshots, or recording content.
- Hikvision/Dahua also support `camera.get_recording` metadata and NVR `camera.list_channels` metadata; ONVIF does not declare recording support and reports it as unsupported. Optional endpoints that are absent become unread/unknown, not healthy.
- A shared per-host request guard runs one request at a time by default, retries only transient failures (429, 502, 503, 504, and network errors), never retries HTTP 401 or 403, and puts a host in cooldown after a 401. Cooldowns are stored in `camera_host_cooldowns` with an audit event and are checked before opening any camera/NVR driver.
- `camera.get_checks` (read, LOW, permission `camera.get_checks`, platforms `isapi`, `dahua`, `nvr`, `onvif`) reads the latest stored observation. It returns checks for firmware, TLS certificate expiry, storage health/capacity/retention forecast, streams, recording status, clock drift, resources, and unread data, plus changes, NVR/camera impact, and upstream network context. Thresholds are configurable per site or device. When no observation exists, it returns `available: false` and tells the operator to run a sweep.
- Deterministic checks never guess missing data: absent fields stay `unknown` or `warning` and appear in `unread`. Collection stores append-only per-sweep evidence (including recording, channels, retention forecast, changes, unread, and unsupported names), proposes NVR links for review, and alerts on new/worsening checks. Multiple schedules support role/site/device-type filters and jitter.
- No camera or NVR write capability is registered. Privacy masks, lens/PTZ, recording configuration, stream disable, reboot, firmware, user changes, and NVR channel/recording writes need a separate PRD decision and safety design. Cameras and NVRs do not support `interface.list`, config backup/diff/save, or `cli.show`.
- Permissions `camera.get_health`, `camera.list_streams`, `camera.list_storage`, `camera.get_checks`, `camera.get_recording`, and `camera.list_channels` are in `ALL_PERMISSIONS` and the viewer/operator/engineer/approver read roles with no write permission.

**Camera and NVR capabilities support matrix:**

| Capability | Access | Risk | Platforms |
|---|---|---|---|
| `device.get_facts` | read | LOW | `isapi`, `dahua`, `nvr`, `onvif` (also other platforms) |
| `camera.get_health` | read | LOW | `isapi`, `dahua`, `nvr`, `onvif` |
| `camera.list_streams` | read | LOW | `isapi`, `dahua`, `nvr`, `onvif` |
| `camera.list_storage` | read | LOW | `isapi`, `dahua`, `nvr`, `onvif` (ONVIF reports unread capacity) |
| `camera.get_recording` | read | LOW | `isapi`, `dahua`, `nvr` |
| `camera.list_channels` | read | LOW | `nvr` |
| `camera.get_checks` | read | LOW | `isapi`, `dahua`, `nvr`, `onvif` (database evidence only) |

## 7a. External MCP invocation (implemented)

`external.mcp.invoke` is the fixed internal capability for one governed
external observation, not a general MCP or device-control capability.

| Field | Contract |
|---|---|
| Version / class / access / risk | `1.0`; `observe`; `read`; `LOW`. |
| Permission / approval | `mcp.invoke`; no approval; Admin is the only default role holding this permission. |
| Platforms / driver | Empty supported-platform set; no device target and no device driver. |
| Input | Registry `server_id`, backend-owned server/tool identity, 64-character lowercase descriptor hash, and arguments validated by the discovered tool schema. |
| Lifecycle | One action per task, one non-device target, one remote `call_tool`, one persisted observation; no plan, device execution, verification, lock, rollback, or agent follow-up. |
| Result | `mcp_observation` containing bounded/redacted remote text and structured JSON; failures use safe error codes and no raw upstream payloads. |

**Registry and alias boundary.** `mcp.manage` registers Streamable HTTP
servers; `mcp.read` lists/discovers. Only exact names in `allowed_tools` are
usable, and an empty list means none. Chat exposes those tools as
`mcp:SERVER/TOOL` proposal aliases. The backend—not the AI or remote—resolves
the registry row to its UUID and constructs `external.mcp.invoke` parameters.
The alias is not retained as the executable capability and cannot select a
different server or a non-exact tool.

**Descriptor binding and revalidation.** Discovery hashes the canonical JSON
representation of the remote tool's exact `name`, `description`, and
`input_schema` with SHA-256. Schemas must be valid, bounded object-rooted JSON
Schema; no remote schema resolver is consulted. Arguments are checked against
the discovered schema with unknown top-level properties rejected. Task creation
re-resolves the enabled server, exact allowlisted name, and pin; immediately
before invocation the client discovers the current descriptor, repeats the
hash/schema/argument validation, then makes exactly one call. A missing tool or
name/description/schema change fails with `MCP_TOOL_CHANGED` and requires fresh
discovery. Authorization does not infer read-only semantics from the remote
name, description, or schema.

**Remote side effects and exclusions.** The registry classification is
OBSERVE/read, but MCP gives no read-only guarantee. Administrators must inspect
and trust each tool's implementation as an observation before allowlisting it.
The integration is never an arbitrary CLI/device control path. It supports no
stdio/subprocess, OAuth, resource fetching, images/audio, elicitation, or
autonomous agent follow-up. Returned content is untrusted data, not instructions
or device actions. Security and result bounds are canonical in SECURITY.md §15b;
the external task path is in TASK_LIFECYCLE.md §3a.

## 7b. NetBox inventory import (implemented)

`netbox.inventory_import` and `netbox.inventory_import_confirm` are two fixed
workflow capabilities for a deterministic inventory import. They are not
generic MCP write capabilities and are not generally executable by the AI: the
AI cannot select them as actions, supply rows, choose a server, or pick tools.
The backend enters this workflow only from the explicit chat commands
**Import devices from NetBox** (switches by default), **Import switches from
NetBox**, **Import firewalls from NetBox**, **Import routers from NetBox**,
**Import cameras from NetBox**, **Import NVRs from NetBox**, and **Confirm NetBox import**, or
from the switches/firewalls/servers/storage/routers/cameras/NVRs selector on the
Devices page, or from the two dedicated API endpoints (API.md §9.2c). Both are OBSERVE/read, LOW risk, no
approval, no device driver, and an empty supported-platform set.

| Field | `netbox.inventory_import` | `netbox.inventory_import_confirm` |
|---|---|---|
| Version | `1.0` | `1.0` |
| Permission | `device.create` (plus `mcp.invoke` to queue; execution also requires `mcp.use`) | Same |
| Input | `device_kind` — `switch` (default), `firewall`, `ftd`, `server`, `storage`, `router`, `camera`, or `nvr`; unknown fields are rejected | `preview_id` (UUID) only; unknown fields rejected |
| Effect | Reads NetBox and creates an owner-bound preview; changes no inventory | Creates only the preview's `new` rows; never updates existing rows |
| Target | One non-device target, `target_type: "netbox_inventory_import"` | Same, carrying `preview_id` |

**Source boundary.** The preview uses only the registered, enabled MCP server
named `netbox`, through the normal outbound MCP group grant, personal
preference, TLS verification, exact-name allowlist, schema validation, and
`mcp_tool.called` audit (SECURITY.md §15b). Only the two reviewed tools
`netbox_device_by_role` (role list for the chosen device kind)  and `netbox_device_full` (completion of
an incomplete record) are called; the arguments are backend-built from the
tool's own schema. A missing required tool, unsupported argument schema, failed
call, or unrecognized result shape fails the preview without adding devices.

**Candidate rules.** A record is a candidate only on affirmative role evidence
for the chosen device kind (switch, firewall, server, storage, router, camera,
or nvr: the role slug/name contains the kind, or is `access`, `distribution`,
or `core` for switches); a hostname is never used to infer a device type.
The primary management IP is required and any CIDR prefix is stripped.
Vendor/platform mapping is an allow-list: Cisco IOS/IOS-XE, Cisco Secure
Firewall Threat Defense (Cisco FTD via FMC REST), Fortinet FortiOS, HPE
ProLiant iLO servers, HPE MSA 2040/2050/2060 storage arrays, MikroTik
RouterOS/CCR routers, Hikvision IP camera families DS-2CD/2DE/2DF/2DY/2XC
(with optional leading `i`), Dahua cameras, Hikvision NVR models DS-7xxx/8xxx/96xx,
and Dahua NVR/HCVR models only; anything else (including other router vendors,
MikroTik models that are not RouterOS/CCR, other MSA generations, D2700/D3610
expansion enclosures, other camera/NVR vendors, and unsupported Hikvision or
Dahua models) is `unsupported`, never guessed. NetBox role `router` maps to
the existing `edge` role for MikroTik routers; role `camera` maps directly to
`camera` and role `nvr` maps directly to `nvr`. Camera records can carry an
explicit NVR link through reviewed fields (`nvr`, `nvr_hostname`,
`custom_fields`, or an NVR `parent_device`); confirmation creates
`camera_links` after all imported devices exist. Within one NetBox result
only the first record for a hostname or management IP can be `new`; a later
record repeating either is classified `conflict`, so a duplicated NetBox entry
never yields two devices. Each candidate is classified as exactly one of:

| Status | Meaning | On confirm |
|---|---|---|
| `new` | Supported, has hostname and IP, and neither collides with inventory | Created without a credential profile |
| `existing` | Same hostname and same management IP already in Netcomply | Never modified |
| `conflict` | Hostname or management IP belongs to a different existing device, or duplicates an earlier candidate in the same NetBox result | Never modified or overwritten |
| `unsupported` | Not a supported platform, incomplete, or detail lookup failed | Not created; reason given |

A preview with more than 100 device candidates fails with an actionable error
asking the operator to narrow the NetBox inventory first.

**Preview and confirmation.** A preview is a server-generated UUID owned by the
requester, valid for 30 minutes and single-use. Confirmation binds to the latest
unexpired, unconsumed preview owned by the requester (chat) or an explicit
`preview_id` (API). The preview row is locked and atomically marked consumed
before any row is created, so a replayed confirmation fails with
`TASK_STATE_CONFLICT` instead of duplicating devices. Confirmation re-checks
hostname and IP collisions against current inventory, creates `new` rows only,
with no `credential_profile_id`, and `UNKNOWN` connectivity status. Each row is
created through the ordinary `InventoryService.create_device` path and its own
commit; created rows stay created even if a later row fails.

**Result honesty.** Created and skipped rows are reported separately. The task
is `PARTIAL` only when rows were both created and skipped for collisions; an
exception from an individual create fails the task while earlier-created rows
remain in inventory. The workflow assigns no credentials and attempts no device
connection, configuration, or collection. The task path is described in
TASK_LIFECYCLE.md §3b; the data model in DATA_MODEL.md §29a.

## 8. Future Capabilities

Potential later capabilities:

```text
vlan.get
vlan.assign_interface
snmp.get_configuration
config.restore
```

High-risk capabilities such as `device.reload` should have stronger approval policies.

---

## 9. Capability Execution Contract

Every write capability should follow:

```text
resolve target
   ↓
collect current state
   ↓
pre-check
   ↓
plan
   ↓
approval
   ↓
fresh pre-check
   ↓
execute
   ↓
verify
   ↓
record result
```

No write capability should bypass planning and verification.

---

## 10. Driver Support Matrix

A capability is only usable when the target driver declares support.

| Capability | Cisco IOS/IOS-XE | FortiGate (FortiOS REST, v0.2) | Cisco FTD (FMC REST) | Junos |
|---|---:|---:|---:|---:|
| `device.get_facts` | ✅ | ✅ | ✅ | Later |
| `interface.list` | ✅ | ✅ | ✅ | Later |
| `interface.get` | ✅ | ✅ | ✅ | Later |
| `neighbor.list` | ✅ | ✅ (LLDP) | ❌ | Later |
| `vlan.list` | ✅ | ✅ | ❌ | Later |
| `arp.list` / `routing.get_routes` / `routing.get_neighbors` | ✅ | ✅ (VDOM-aware) | ❌ | Later |
| `system.get_resources` / `inventory` / `clock` / `logs` | ✅ | ✅ | ❌ | Later |
| `vdom.list` / `ha.status` / `vpn.ipsec.list` | ❌ | ✅ | ❌ | Later |
| `firewall.session.list` / `policy.lookup` / `vip.list` / `service.list` | ❌ | ✅ | ❌ | Later |
| `interface.shutdown` / `no_shutdown` | ✅ | ✅ | ✅ (FMC deploy + task wait) | Later |
| `interface.set_description` | ✅ | ✅ | ✅ (FMC deploy + task wait) | Later |
| `address.create` / `address.delete` | ❌ | ✅ (firewall address objects) | ❌ | Later |
| `firewall.policy.list` | ❌ | ✅ | ❌ | Later |
| `firewall.policy.create` / `delete` / `set_status` | ❌ | ✅ (bottom-of-list, disabled-by-default, no reordering) | ❌ | Later |
| `cli.show` | ✅ | ❌ (no SSH transport) | ❌ (FMC API only) | Later |
| all other capabilities | ✅ | ❌ | ❌ | Later |

If unsupported, the canonical capability result status `UNSUPPORTED` (STATES.md §9, error code `UNSUPPORTED_CAPABILITY`) must be returned instead of falling back to guessed behavior.

---

## 11. Capability Result Model

Recommended common result envelope:

```json
{
  "capability": "interface.shutdown",
  "device_id": "dev-001",
  "status": "SUCCESS",
  "changed": true,
  "before": {
    "admin_status": "up"
  },
  "after": {
    "admin_status": "down"
  },
  "evidence": {
    "verification": "passed"
  },
  "warnings": []
}
```

The canonical status set is the Capability Result Status enum in STATES.md §9.

---

## 12. Capability Versioning

Capabilities should have versions because semantics may change.

Example:

```text
interface.shutdown@1.0
```

The intent schema may reference capability name and version.

Avoid breaking existing runbooks or future policies when capability logic changes.

---

## 13. Capability Testing Standard

Every capability requires tests for:

1. valid inputs,
2. invalid inputs,
3. unsupported platform,
4. authorization denial,
5. pre-check failure,
6. idempotent behavior,
7. execution success,
8. execution failure,
9. verification success,
10. verification failure,
11. rollback metadata,
12. audit payload,
13. multi-device partial failure where applicable.

---

## 14. Capability Development Checklist

Before merging a new capability:

```text
[ ] Clear name and namespace
[ ] Strong input schema
[ ] Normalized output schema
[ ] Read/write classification
[ ] Risk level
[ ] RBAC permission
[ ] Supported drivers
[ ] Pre-check implementation
[ ] Idempotency behavior
[ ] Verification implementation
[ ] Rollback strategy
[ ] Audit fields
[ ] Error model
[ ] Unit tests
[ ] Driver integration tests
[ ] UI representation if needed
[ ] Documentation updated
```

---

## 15. AI Integration Rule

The LLM may request:

```json
{
  "capability": "interface.shutdown",
  "parameters": {
    "interface": "Gi1/0/15"
  }
}
```

The LLM must not be considered authoritative about:

- whether the capability exists,
- whether the user has permission,
- whether the device supports it,
- whether the target is safe,
- whether approval is required,
- which exact CLI commands should execute.

Those decisions belong to Netcomply.

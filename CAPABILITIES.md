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

This capability requires special validation. Do not assume commands are safe simply because they begin with `show`. Driver implementations validate the command against platform-specific policy.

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

Config-line-backed writes (voice VLAN, portfast, storm control) verify via
`show running-config interface` readback because the normalized interface
model does not carry those fields. Port-security writes verify via the verbose
`show port-security interface <name>` read — the summary table omits quiet
ports and cannot confirm their state.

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

| Capability | Cisco IOS/IOS-XE | FortiGate (FortiOS REST, v0.2) | Junos |
|---|---:|---:|---:|
| device.get_facts | ✅ | ✅ | Later |
| interface.list | ✅ | ✅ | Later |
| interface.get | ✅ | ✅ | Later |
| neighbor.list | ✅ | ✅ (LLDP) | Later |
| vlan.list | ✅ | ✅ | Later |
| interface.shutdown / no_shutdown | ✅ | ✅ | Later |
| interface.set_description | ✅ | ✅ | Later |
| address.create / address.delete | ❌ | ✅ (firewall address objects) | Later |
| firewall.policy.list | ❌ | ✅ | Later |
| firewall.policy.create / delete / set_status | ❌ | ✅ (bottom-of-list, disabled-by-default, no reordering) | Later |
| cli.show | ✅ | ❌ (no SSH transport) | Later |
| all other capabilities | ✅ | ❌ | Later |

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

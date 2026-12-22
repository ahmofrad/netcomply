# Netcomply Device Driver Architecture

## 1. Purpose

Device drivers isolate vendor-specific network behavior from the rest of Netcomply.

The core application should work with normalized capabilities and normalized data.

It should not need to know whether a Cisco IOS-XE switch uses:

```text
show interfaces status
```

or whether another vendor requires an API request or NETCONF RPC.

---

## 2. Architectural Model

```text
Task
 ↓
Capability
 ↓
Planner
 ↓
Execution Engine
 ↓
Device Driver
 ↓
Transport
 ↓
Device
```

Examples:

```text
interface.list
  ↓
CiscoIOSDriver
  ↓
SSHTransport
```

Future:

```text
firewall.policy.list
  ↓
FortiGateDriver
  ↓
RESTTransport
```

---

## 3. Driver Responsibilities

A driver is responsible for:

- platform-specific connectivity expectations,
- supported capability declaration,
- command/API generation,
- raw response handling,
- parsing,
- normalization,
- platform-specific pre-check helpers,
- platform-specific verification,
- error translation.

A driver is not responsible for:

- user authentication,
- RBAC,
- approval policy,
- global task state,
- AI interpretation,
- cross-device orchestration.

---

## 4. Driver Interface

Conceptual Python interface:

```python
class DeviceDriver:
    platform: str

    def supported_capabilities(self) -> set[str]:
        ...

    async def open(self) -> None:
        ...

    async def close(self) -> None:
        ...

    async def get_facts(self):
        ...

    async def execute_capability(
        self,
        capability: str,
        parameters: dict,
        context: ExecutionContext,
    ):
        ...
```

A more explicit approach may use capability-specific methods:

```python
class DeviceDriver:
    async def get_facts(self): ...
    async def list_interfaces(self, filters): ...
    async def get_interface(self, interface): ...
    async def shutdown_interface(self, interface): ...
    async def no_shutdown_interface(self, interface): ...
```

Either approach is acceptable if higher application layers remain capability-driven.

---

## 5. Transport Abstraction

Transport and vendor logic should remain separable.

Potential transports:

```text
SSH
REST
NETCONF
RESTCONF
gNMI
```

Conceptual interface:

```python
class Transport:
    async def connect(self): ...
    async def close(self): ...
```

SSH specialization:

```python
class CliTransport(Transport):
    async def send_command(self, command: str): ...
    async def send_config(self, commands: list[str]): ...
```

---

## 6. Cisco IOS/IOS-XE v0.1 Driver

Initial platform identifiers should be explicit.

Example:

```text
vendor: cisco
platform: ios
platform: iosxe
```

Avoid one ambiguous `"cisco"` platform field for all products because future support may include:

```text
ios
iosxe
nxos
asa
ftd
```

with materially different behavior.

---

## 7. Connection Lifecycle

Recommended sequence:

```text
Load device
  ↓
Load credential reference
  ↓
Resolve secret (password + optional enable_secret)
  ↓
Construct transport
  ↓
Validate host key against device_host_keys (TOFU, SECURITY.md §10.1)
  ↓
Connect
  ↓
Detect/confirm prompt
  ↓
Privilege-escalate via enable_secret when configured and required
  ↓
Run capability
  ↓
Close session
```

Host-key rules for v0.1:

- First successful connection stores the fingerprint (`device_host_keys`, DATA_MODEL.md §9.1) and emits `device.host_key_enrolled`.
- A changed fingerprint fails the connection with `HOST_KEY_MISMATCH`; drivers must not auto-overwrite stored fingerprints.
- Re-enrollment is an explicit administrative API action (API.md §9.7).

Privilege escalation:

- If the credential profile carries an `enable_secret` and the session lands below privileged level, the driver escalates before running privileged commands.
- The enable secret is decrypted only immediately before use and never logged (SECURITY.md §8).

For batches, persistent pooled connections may be introduced later.

---

## 8. Normalization

Raw Cisco data must be normalized.

Example raw:

```text
Gi1/0/15  User-Desk  notconnect 100 auto auto 10/100/1000BaseTX
```

Normalized:

```json
{
  "name": "GigabitEthernet1/0/15",
  "short_name": "Gi1/0/15",
  "description": "User-Desk",
  "admin_status": "up",
  "oper_status": "down",
  "mode": "access",
  "access_vlan": 100
}
```

Application code outside the driver/parser layer should consume the normalized form.

---

## 9. Parsing Strategy

v0.1 decision:

- **Primary:** TextFSM with the `ntc-templates` library for common Cisco IOS/IOS-XE show commands.
- **Fallback:** hand-rolled, driver-local parsers only where no suitable template exists or the template is demonstrably wrong. Every hand-rolled parser needs fixture-driven regression tests (TESTING.md §9).
- **Not used as primary parser:** Genie/pyATS (heavy dependency for the initial slice) and LLM-based parsing.

If ecosystem maturity justifies it later, Genie/pyATS may be introduced per-command without changing the normalized output models.

Do not use an LLM as the primary parser for deterministic network command output. An LLM may help summarize already-parsed results, but parser correctness must remain testable.

---

## 10. Interface Identifier Normalization

Cisco may represent the same interface as:

```text
Gi1/0/15
GigabitEthernet1/0/15
```

The driver should normalize interface identifiers.

Recommended normalized record:

```json
{
  "name": "GigabitEthernet1/0/15",
  "short_name": "Gi1/0/15"
}
```

Input matching should detect ambiguity.

Never silently guess if:

```text
Gi1/0/1
```

could map to multiple resources due to stack/member context or parsing issues.

---

## 11. Device Facts

`device.get_facts` should ideally gather:

```text
hostname
vendor
platform
model
serial_number
os_version
uptime
stack information
```

A connectivity test may also call `device.get_facts`.

---

## 12. Read Capability Implementation

Example `interface.list` sequence on Cisco IOS/IOS-XE may use multiple commands:

```text
show interfaces status
show interfaces switchport
show etherchannel summary
show cdp neighbors
show lldp neighbors
```

Netcomply may need to combine data from several commands to derive:

```text
mode
port-channel membership
neighbor
uplink likelihood
```

The driver should expose one normalized result, not force upper layers to join raw command outputs.

---

## 13. Write Capability Implementation

Example `interface.shutdown`:

Possible configuration sequence:

```text
configure terminal
interface GigabitEthernet1/0/15
shutdown
end
```

The exact sequence belongs in the driver implementation, not in an AI prompt.

Before execution, the planner/safety layer should already have approved the normalized change.

---

## 14. Verification

After configuration, the driver should query state again.

For `interface.shutdown`:

```text
Expected:
admin_status == down
```

Command acceptance alone is not enough.

Verification failures must be returned separately from transport failures.

---

## 15. Error Translation

Drivers should translate low-level exceptions into normalized application errors.

Examples:

```text
DEVICE_UNREACHABLE
AUTHENTICATION_FAILED
HOST_KEY_MISMATCH
COMMAND_TIMEOUT
COMMAND_REJECTED
PARSING_FAILED
CAPABILITY_UNSUPPORTED
VERIFICATION_FAILED
```

Preserve detailed diagnostic information internally but return safe messages to users.

---

## 16. Configuration Mode Safety

The driver should use a predictable config-mode lifecycle.

Requirements:

- do not leave sessions stuck in configuration mode,
- handle privilege escalation intentionally,
- handle prompt changes,
- cleanly close sessions,
- detect failed/invalid commands,
- never continue blindly after a configuration error.

---

## 17. Idempotency

Drivers should support capability-level idempotency.

Example:

```text
interface.shutdown
```

If current state is already:

```text
admin_status = down
```

the driver/control plane should return:

```text
NO_CHANGE
```

rather than applying redundant configuration.

---

## 18. Rollback

Rollback behavior belongs partly to capability semantics and partly to driver implementation.

For simple interface changes:

```text
shutdown
↔
no shutdown
```

For complex configuration, a future driver may need:

- checkpoint,
- candidate configuration,
- configuration replace,
- saved pre-change configuration.

Drivers must not claim rollback support unless it is implemented and tested.

---

## 19. Session Reuse

Initial implementation may use one session per task/device.

Future optimization may introduce:

- connection pooling,
- worker-local session reuse,
- bounded concurrency.

Security and correctness take precedence over connection optimization.

---

## 20. Multi-Device Execution

The execution engine, not the driver, controls parallelism.

Driver methods operate against one device context.

This separation enables:

```text
10 devices
→ execution engine schedules workers
→ each worker invokes driver
```

A driver should not internally fan out to arbitrary devices.

---

## 21. Driver Capability Declaration

Each driver should explicitly declare support.

Example:

```python
SUPPORTED_CAPABILITIES = {
    "device.get_facts",
    "device.get_config",
    "interface.list",
    "interface.get",
    "interface.shutdown",
    "interface.no_shutdown",
    "interface.set_description",
    "config.backup",
    "cli.show",
}
```

If a capability is absent, Netcomply returns:

```text
UNSUPPORTED_CAPABILITY
```

No fallback guessing.

---

## 22. Driver Directory Structure

Recommended:

```text
backend/app/devices/
├── base/
│   ├── driver.py
│   ├── transport.py
│   ├── exceptions.py
│   └── models.py
│
├── transports/
│   ├── ssh.py
│   ├── rest.py
│   └── netconf.py
│
└── cisco_ios/
    ├── driver.py
    ├── capabilities/
    │   ├── device.py
    │   └── interface.py
    ├── parsers/
    ├── commands.py
    └── tests/
```

---

## 23. Driver Test Strategy

### Unit tests

Mock transport output.

Test:

- parser behavior,
- normalization,
- capability command generation,
- error handling.

### Integration tests

Use lab devices or emulators.

Validate:

- authentication,
- commands,
- prompt handling,
- configuration mode,
- verification.

### Regression fixtures

Store sanitized device outputs as fixtures.

Example:

```text
tests/fixtures/cisco_iosxe/
├── show_version.txt
├── show_interfaces_status.txt
├── show_interfaces_switchport.txt
└── show_etherchannel_summary.txt
```

### Safety rule

Automated CI must never run destructive integration tests against production inventory.

---

## 24. Adding a New Driver

Checklist:

```text
[ ] Define vendor/platform identifiers
[ ] Implement transport choice
[ ] Implement device facts
[ ] Declare supported capabilities
[ ] Implement required parsers
[ ] Normalize outputs
[ ] Implement pre-check helpers
[ ] Implement write operations
[ ] Implement verification
[ ] Implement normalized errors
[ ] Add unit fixtures
[ ] Add integration tests
[ ] Update CAPABILITIES.md support matrix
[ ] Update documentation
```

---

## 25. FortiGate Driver (implemented in v0.2)

FortiGate uses the **REST monitor API** rather than SSH — the JSON responses
are structured, so parsing is deterministic and no TextFSM templates are
needed. The task, planning, approval, execution, and audit layers are
unchanged.

```text
Driver:    FortiOSDriver (app/devices/fortios/)
Transport: HTTPS, device-configured port (443 default)

Auth mapping (credential profile):
  username "token"  → password is the FortiOS REST API token (Bearer)
  any other username → HTTP Basic first; on 401, GUI session login
  (POST /logincheck + session cookie + X-CSRFTOKEN) — FortiOS commonly
  rejects REST basic auth for local admin accounts while GUI login works.
  Sessions are re-established on expiry (401 → re-login once, then retry).

Reads (normalized):
  device.get_facts   /api/v2/monitor/system/status (hostname/model); serial
                     and version come from the response ENVELOPE, present on
                     every API response (including errors)
  interface.list     CMDB /api/v2/cmdb/system/interface merged with the
                     monitor table for link state (logical interfaces follow
                     admin state — they have no physical link). The monitor
                     table is a dict keyed by name on FortiOS 7.2 (a list on
                     some versions — both handled).
  interface.get      same, filtered
  vlan.list          CMDB interfaces of type vlan
  neighbor.list      LLDP: /api/v2/monitor/network/lldp/neighbors (7.2) with
                     /api/v2/monitor/lldp/neighbors fallback (7.4+). Local
                     port index maps to portN. Neighbor system_desc is
                     truncated to its first line for display.
  firewall.policy.list  CMDB /api/v2/cmdb/firewall/policy. Normalized rows
                     carry policy_id/name/status/action, src/dst interfaces
                     and addresses, services, schedule, nat, log_traffic, and
                     the UTM security-profile fields (utm_status master
                     switch, av_profile, ips_sensor, webfilter_profile,
                     application_list, ssl_ssh_profile). Profile fields are
                     always present — empty means "not attached" — so "which
                     policies lack Antivirus" is answerable deterministically;
                     the chat summarizer digest adds exact aggregates
                     (missing_av_profile, missing_av_policy_ids,
                     missing_av_policies — full detail rows for exactly the
                     policies without AV, capped at 100 — by_utm_status,
                     by_av_profile) computed over the full result.
  vdom.list          CMDB /api/v2/cmdb/system/vdom (gracefully falls back to
                     single-VDOM root when multi-VDOM is disabled).
                     Setting `device.vdom` or passing `vdom` scopes CMDB &
                     monitor reads/writes via `?vdom=`; `vdom="*"` fans out
                     reads across all configured VDOMs.
  system.get_resources  /api/v2/monitor/system/resource/usage (CPU & memory)
  system.get_inventory  /api/v2/monitor/system/status (chassis PID/serial/OS)
  system.get_clock   /api/v2/monitor/system/time + CMDB system/ntp
  system.get_logs    /api/v2/log/memory/event/system (disk fallback, redacted)
  arp.list           /api/v2/monitor/network/arp (system/arp fallback)
  routing.get_routes /api/v2/monitor/router/ipv4 (CIDR & nexthop normalized)
  routing.get_neighbors  /api/v2/monitor/router/{bgp,ospf}/neighbors
  ha.status          CMDB system/ha + monitor/system/ha-checksums & ha-peer
  firewall.session.list  /api/v2/monitor/firewall/session (filtered & bounded)
  firewall.policy.lookup /api/v2/monitor/firewall/policy-lookup (5-tuple match)
  vpn.ipsec.list     /api/v2/monitor/vpn/ipsec (Phase-1 & Phase-2 tunnels)
  firewall.vip.list  CMDB /api/v2/cmdb/firewall/vip
  firewall.service.list CMDB /api/v2/cmdb/firewall.service/custom

Validated against a FortiGate-1800F running FortiOS 7.2.13 (lab: FW-HQ-01).

Writes (added after live read validation):
  interface.shutdown / no_shutdown / set_description — CMDB PUT delta to
    /api/v2/cmdb/system/interface/{name} (status/description fields)
  address.create / address.delete — CMDB POST/DELETE on firewall/address
    (type ipmask; CIDR params are normalized to FortiOS "ip netmask" form).
    Both verified by re-reading the object.
  firewall.policy.create / delete / set_status — CMDB on firewall/policy.
    Risk design (validated on the lab 1800F):
    * CMDB-created policies land at the END of the rule list (before the
      implicit deny) — they cannot shadow existing rules until an operator
      reorders them. Reordering (action=move) is intentionally unsupported.
    * New policies default to status=disable; enabling is a separate,
      explicitly approved action.
    * The planner blocks any policy naming the management interface (the one
      holding the device's management IP) in srcintf/dstintf.
    * Names are the identity: same name + same fields = NO_CHANGE; same name
      with different fields = BLOCKED (POLICY_CONFLICT); delete/set_status
      with multiple same-name matches = BLOCKED (ambiguous).
  All writes flow through the standard plan → approval → fresh pre-check →
  execute → verify path; idempotency via CMDB readback.

Not supported yet: cli.show, device.get_users, firewall policy REORDERING,
policy edits in place (create+delete only), and route changes.

Security notes:
- TOFU peer certificate pinning applies via `get_host_key()` (SHA-256 X.509
  fingerprint stored in `device_host_keys`).
- TLS PKI verification defaults to `false` for self-signed TOFU labs
  (`NETCOMPLY_FORTIOS_VERIFY_TLS=false`) and can be enabled via
  `NETCOMPLY_FORTIOS_VERIFY_TLS=true` and optional `NETCOMPLY_FORTIOS_CA_BUNDLE`.
- API tokens/credentials are read from the credential profile like any other
  secret; they are never logged or returned by the API.
```

---

## 25b. NETCONF transport for Cisco IOS-XE (v0.3)

The driver registry is transport-aware: `(vendor, platform, transport)` picks
the driver, with the SSH-era bare registration as the fallback. IOS-XE devices
can be managed over NETCONF (YANG over the SSH subsystem, port 830) by setting
the device transport to `netconf`.

```text
Driver:    NetconfIOSXEDriver (app/devices/cisco_ios/netconf_driver.py)
Transport: NETCONF over SSH, port 830 (scrapli-netconf + asyncssh)
Reads:     device.get_facts (Cisco-IOS-XE-native hostname/version),
           interface.list / interface.get (ietf-interfaces state merged with
           the native interface config: description, switchport mode, access
           VLAN, native VLAN, port-channel membership)

Notes:
- TOFU host-key enrollment applies unchanged (NETCONF rides SSH; the same
  server identity is verified).
- Parsing is pure functions on XML (defusedxml — NETCONF payloads are
  network-originated, so entity expansion is blocked at the parser).
- duplex is not carried by ietf-interfaces state; it stays null over NETCONF.
- Writes (edit-config, running datastore, rollback-on-error advertised):
  interface.shutdown / no_shutdown (NETCONF delete op) / set_description
  (XML-escaped). Validated live on the C9200L (17.15.3) over port 830.
- Validated against a C9200L on IOS-XE 17.15.3 (netconf-yang on port 830).
  The device needs `netconf-yang` + `netconf ssh` configured, and port 830
  reachable (control-plane ACLs can silently block it).
```

RESTCONF (same section, v0.3): `RestconfIOSXEDriver` serves the same three
reads over YANG-modeled JSON on HTTPS 443. The TLS peer certificate is
fingerprinted and pinned through the existing TOFU host-key policy (same as
the FortiOS driver). Device onboarding needs `restconf` +
`ip http secure-server` configured and 443 reachable. Per-item keypaths are
not served on 17.15 — reads use the collection URIs and filter locally.

---

## 25c. Cisco Secure Firewall Threat Defense Driver (FMC REST API)

Cisco Secure Firewall Threat Defense (FTD) runs FTD software, not IOS-XE, so it
has its own driver. The management path is a Firewall Management Center (FMC)
REST API. One FMC manages many FTDs.

```text
Driver:    FtdFmcDriver (app/devices/cisco_ftd/)
Platform:  vendor cisco, platform ftd, device type firewall, transport https
           (registered for https only; an ssh transport has no driver)

Settings:
  NETCOMPLY_FTD_FMC_URL                    base URL of FMC (required; https://)
  NETCOMPLY_FTD_FMC_VERIFY_TLS             true by default
  NETCOMPLY_FTD_FMC_TIMEOUT_SECONDS        30
  NETCOMPLY_FTD_FMC_DEPLOY_TIMEOUT_SECONDS 1200
  NETCOMPLY_FTD_FMC_DEPLOY_POLL_SECONDS    10

Credentials (credential profile):
  username/password = FMC API user for POST /api/fmc_platform/v1/auth/generatetoken
  The device row hostname and management IP identify the managed FTD in FMC.
  The driver matches FMC device records by hostName/name filter, then scans
  device records for hostname or managementIp. Zero or multiple matches fail;
  it never guesses.
  Tokens last 30 minutes. A 401 triggers one refreshtoken call and retry; if
  refresh fails, the driver logs in again once with the profile credentials.

Reads (normalized):
  device.get_facts   FMC device record: hostName/name, model, serialNumber,
                     softwareVersion
  interface.list     FMC physicalinterfaces (expanded, paged): name, ifname,
  interface.get      description, enabled, mode, managementOnly
                     admin_status from enabled; oper_status is "unknown"
                     (FMC config records have no live link state)
                     managementOnly=true sets is_uplink=true so the existing
                     shutdown safety matrix blocks management interfaces

Writes (plan -> approval -> pre-check -> lock -> apply -> verify -> audit):
  interface.shutdown / interface.no_shutdown
      PUT physicalinterfaces/{id} with the full FMC object and enabled false/true
  interface.set_description
      PUT physicalinterfaces/{id} with the full FMC object and new description
  After the PUT, the driver reads deployment/deployabledevices for the pending
  change version, POSTs deployment/deploymentrequests (forceDeploy=false,
  ignoreWarning=false) and polls job/taskstatuses until Deployed/Completed/
  Success/Succeeded. Failed tasks or timeout raise COMMAND_REJECTED /
  COMMAND_TIMEOUT, so verification cannot claim success. Verification re-reads
  the interface; rollback uses the existing inverse capability.

Not supported for ftd: cli.show, config.backup, device.get_config,
neighbor.list, vlan.list, firewall policy/address capabilities.

Security notes:
- FMC credentials are read from the credential profile like other secrets.
- TLS verification is on by default. FMC is a shared manager, so per-device
  SSH host-key TOFU does not apply (get_host_key returns None).
- Status: implemented against documented FMC response shapes with
  httpx.MockTransport fixtures (tests/unit/test_ftd_driver.py).
  NOT yet validated against a live FMC/FTD; do that before production use.

---

## 25d. FortiManager & FortiAnalyzer Drivers (JSON-RPC)

FortiManager (`fortimanager`) and FortiAnalyzer (`fortianalyzer`) share an
async JSON-RPC 2.0 client (`app/integrations/fortinet_manager.py`, `POST /jsonrpc`)
supporting `/sys/login/user` session auth (+ automatic re-login on expiry) or
Bearer API tokens (`username="token"`), configurable TLS/CA verification
(`NETCOMPLY_FORTIMANAGER_VERIFY_TLS`, `NETCOMPLY_FORTIANALYZER_VERIFY_TLS`),
optional URL overrides (`NETCOMPLY_FORTIMANAGER_URL`,
`NETCOMPLY_FORTIANALYZER_URL`), and SHA-256 TLS TOFU pinning.

```text
FortiManagerDriver (vendor=fortinet, platform=fortimanager, device_type=management):
  device.get_facts, fortimanager.adom.list, fortimanager.device.list,
  fortimanager.package.list, firewall.policy.list, fortimanager.install.preview

FortiAnalyzerDriver (vendor=fortinet, platform=fortianalyzer, device_type=management):
  device.get_facts, system.get_logs, fortianalyzer.device.list,
  fortianalyzer.logs.search (traffic/event/utm/attack logview search + poll)
```

---

## 25e. FortiWeb WAF Driver (REST API `/api/v2.0/...`)

FortiWeb (`vendor=fortinet`, `platform=fortiweb`, `device_type=waf`, `transport=https`)
uses FortiWeb's REST v2.0 API with either Bearer API tokens (`username="token"`) or
`/api/v2.0/user/login` token sessions (plus Basic auth fallback), configurable TLS
settings (`NETCOMPLY_FORTIWEB_VERIFY_TLS`, `NETCOMPLY_FORTIWEB_CA_BUNDLE`), and
X.509 SHA-256 TOFU pinning (`get_host_key()`).

```text
Reads (normalized):
  device.get_facts, device.get_config, config.backup, interface.list, interface.get,
  system.get_resources, system.get_inventory, system.get_clock, ha.status,
  waf.virtual_server.list, waf.server_pool.list, waf.policy.list, waf.cert.list,
  waf.logs.attack, waf.logs.traffic, waf.ip_list.list

Approval-gated writes (plan -> pre-check -> approval -> lock -> verify -> rollback metadata):
  waf.server_pool.set_member_status  (blocks disabling the last healthy pool member)
  waf.ip_list.add / waf.ip_list.remove (blocks blacklisting the device management IP)
  waf.policy.set_status
```

---

## 25f. Cisco NX-OS Driver (`cisco/nxos`)

`CiscoNXOSDriver` (`app/devices/cisco_nxos/`) connects over async SSH using Scrapli
`AsyncNXOSDriver` and parses operational output with `ntc-templates` (`cisco_nxos`),
enforcing SSH host-key TOFU pinning via `get_scrapli_host_key`.

Supported capabilities: `device.get_facts`, `device.get_config`, `config.backup`,
`config.diff`, `interface.list`, `interface.get`, `interface.errors`,
`interface.summary`, `neighbor.list`, `vlan.list`, `mac.list`, `arp.list`,
`routing.get_routes`, `routing.get_neighbors`, `redundancy.list` (HSRP),
`etherchannel.list`, `vrf.list`, `acl.list`, `system.get_resources`,
`system.get_environment`, `system.get_inventory`, `system.get_clock`, `system.get_logs`,
`interface.get_transceiver`, platform-aware `cli.show` & `cli.diagnostic`, plus writes
`interface.shutdown`, `interface.no_shutdown`, `interface.set_description`,
`interface.set_vlan`, `vlan.create`, `vlan.delete`, `config.save`.

---

## 25g. Cisco ASA Driver (`cisco/asa`)

`CiscoASADriver` (`app/devices/cisco_asa/`) connects over async SSH using Scrapli
`AsyncGenericDriver` configured with ASA privilege escalation and `terminal pager 0`,
parsing outputs with `ntc-templates` (`cisco_asa`).

Supported capabilities: `device.get_facts`, `device.get_config`, `config.backup`,
`interface.list`, `interface.get`, `interface.errors`, `arp.list`,
`routing.get_routes`, `routing.get_neighbors`, `acl.list`, `ha.status` (`show failover`),
`vpn.ipsec.list` (`show crypto ipsec sa`), `system.get_resources`,
`system.get_inventory`, `system.get_logs`, platform-aware `cli.show` &
`cli.diagnostic`, plus writes `interface.shutdown`, `interface.no_shutdown`,
`interface.set_description`, `config.save`.

---

## 25h. Multi-Vendor ("etc.") Outbound MCP Connector Pattern

Additional vendor OSes and infrastructure tools (e.g., LibreNMS SNMP monitoring,
Zabbix/PRTG alerts, NetBox CMDB, MikroTik RouterOS, Juniper Junos, Arista EOS via
Ansible/Nornir MCP) integrate cleanly without bypassing Netcomply's control plane by
registering a Streamable HTTP server via `/api/v1/mcp-servers` (connector blueprints
exposed via `GET /api/v1/mcp-servers/templates` and in Settings -> MCP). Each tool
remains SHA-256 descriptor-pinned, RBAC-gated, and explicitly allow-listed before AI
chat or `agent_loop` can invoke it.

---

## 25i. HPE ProLiant iLO Driver (Redfish HTTPS API)

HPE ProLiant servers are managed through the iLO Redfish HTTPS service. One iLO
manages one server, so the device row holds the server hostname and iLO
management IP.

```text
Driver:    HpeIloDriver (app/devices/hpe_ilo/driver.py)
Platform:  vendor hpe, platform ilo, device type server, role server,
           transport https (registered for https and as the default transport)

Settings:
  NETCOMPLY_ILO_VERIFY_TLS            false by default (TOFU pinning via GetHostKey)
  NETCOMPLY_ILO_CA_BUNDLE             optional CA bundle path (PKI verification)
  NETCOMPLY_ILO_TIMEOUT_SECONDS       30
  NETCOMPLY_ILO_POWER_TIMEOUT_SECONDS 120
  NETCOMPLY_ILO_POWER_POLL_SECONDS    2

Credentials (credential profile):
  username/password = iLO user name and password, sent with HTTP Basic over HTTPS.
  TLS: peer X.509 SHA-256 fingerprint is pinned through the normal TOFU
  host-key policy when verification is off; CA bundle or verify=true enforces
  PKI verification. iLO credentials are never logged.

Redfish endpoints used:
  GET  /redfish/v1/Systems/1/            (fallback: /redfish/v1/Systems/ first
  GET  /redfish/v1/Managers/1/           sole member; zero or multiple fail)
  GET  /redfish/v1/Chassis/1/            (same single-member fallback)
  GET  /redfish/v1/Chassis/1/Power/      power draw and power supplies
  GET  /redfish/v1/Chassis/1/Thermal/    temperatures
  GET  /redfish/v1/Systems/1/EthernetInterfaces/ + per-member detail
  POST /redfish/v1/Systems/1/Actions/ComputerSystem.Reset
       body {"ResetType": "On" | "GracefulShutdown"}

Reads (normalized):
  device.get_facts   Model, SerialNumber, and Manager FirmwareVersion (iLO)
  interface.list     system EthernetInterfaces: Id/Name, Description, admin state
  interface.get      from InterfaceEnabled/Status.State, link state from LinkStatus,
                     speed from SpeedMbps
  system.get_health  overall Status.Health, PowerState, Manufacturer, Model,
                     SerialNumber, BiosVersion, iLO FirmwareVersion, memory and
                     processor HealthRollup, PowerConsumedWatts, power supplies
                     (name, health, state, output watts), temperatures (name,
                     reading Celsius, health, state)

Writes (plan -> approval -> pre-check -> lock -> apply -> verify -> audit):
  server.power_on   ResetType On; idempotent when already On; polls PowerState
                    until On; rollback metadata = server.power_off
  server.power_off  ResetType GracefulShutdown; idempotent when already Off;
                    polls PowerState until Off; rollback metadata = server.power_on
  Planning and execution pre-checks block protected devices and refuse actions
  whose current power state is not the expected opposite state. Verification
  re-reads PowerState after the driver poll. Rollback restores power state only;
  it does not restore the operating system or running workloads.

Not supported for ilo: server.power_restart (no reliable rollback/verification),
cli.show, config backup, interface writes, switch/firewall capabilities.

Status: implemented against documented HPE iLO 5 Redfish response shapes with
httpx.MockTransport fixtures (tests/unit/test_hpe_ilo_driver.py and
integration/test_hpe_ilo_ops.py). NOT yet validated against a live iLO; do that
before production use.

---

## 25j. HPE MSA Storage Driver (HTTPS XML API, read-only)

HPE MSA 2040/2050/2060 storage arrays are managed through the MSA HTTPS XML
API (port 443). MSA storage support in this release is **inventory and
monitoring only, read-only**. The driver sends only a fixed allow-list of
`show` commands and has no write capabilities. Expansion enclosures
(D2700/D3610) have no standalone management path and stay unsupported in
NetBox import; add the parent array instead.

```text
Driver:    HpeMsaDriver (app/devices/hpe_msa/driver.py)
Platform:  vendor hpe, platform msa, device type storage, role storage,
           transport https (registered for https and as the default transport)

Settings:
  NETCOMPLY_MSA_VERIFY_TLS     false by default (TOFU pinning via GetHostKey)
  NETCOMPLY_MSA_CA_BUNDLE      optional CA bundle path (PKI verification)
  NETCOMPLY_MSA_TIMEOUT_SECONDS 30

Credentials (credential profile):
  username/password = a local MSA user (use a dedicated monitor-role user with
  API access; never the default manage account). Login order:
  GET /api/login (HTTP Basic) -> GET /api/login/<sha256(user + "_" + password)>
  -> GET /api/login/<md5(user + "_" + password)> (legacy MSA 2040 fallback).
  Never plain HTTP. The password, login hash, and session key are never logged;
  the session key stays in memory only and is closed best effort at close().
  TLS: peer X.509 SHA-256 fingerprint is pinned through the normal TOFU
  host-key policy when verification is off; CA bundle or verify=true enforces
  PKI verification.

API calls used (dataType: ipa, XML; sessionKey header on every show):
  GET /api/show/system       system name, vendor, product ID/model, midplane
                             serial number, health, health reason, enclosures
  GET /api/show/controllers  controller A/B status, serial, hardware/firmware
  GET /api/show/enclosures   enclosure IDs, model, serial, health, status
  GET /api/show/pools        pool name, serial, total/available capacity,
                             health, status, disk and volume counts
  GET /api/show/volumes      volume name, pool, size, health, status
  GET /api/show/disks        disk ID, enclosure/slot, model, serial, size,
                             usage, health, status
  An expired/rejected session key triggers one re-login and one retry.
  Response size is bounded (2 MB) and list rows are capped (256 pools,
  1000 volumes, 1000 disks).

Reads (normalized):
  device.get_facts     system name/model/serial and controller firmware version
  storage.get_health   system health and reason, controllers, enclosures, pool
                       usage, disk/volume health summaries (total/failed/degraded)
  storage.list_pools   pool capacity, health, status, disk/volume counts
  storage.list_volumes volume pool, size, health, status
  storage.list_disks   disk enclosure/slot, model, serial, size, usage, health,
                       status

Writes: none. All four storage capabilities are OBSERVE/read/LOW and need no
approval. Volume deletion, pool/disk-group changes, host mapping changes,
controller actions, and firmware updates can lose data or cause an outage and
have no reliable inverse; they need a future PRD change and storage-specific
safety design. Never send set/create/delete/restart/fail/unfail commands.

Error mapping: timeout -> COMMAND_TIMEOUT; TLS or connection failure ->
DEVICE_UNREACHABLE; login 401/403 after all login methods ->
AUTHENTICATION_FAILED; rejected show command -> COMMAND_REJECTED; malformed,
empty, oversized, or non-XML response -> PARSING_FAILED.

Status: implemented against documented HPE MSA 2040/2050/2060 XML API shapes
with httpx.MockTransport fixtures (tests/unit/test_hpe_msa_driver.py and
integration/test_hpe_msa_ops.py). NOT yet validated against a live MSA array;
do that before production use.

---

## 25k. MikroTik RouterOS Driver (SSH CLI)

MikroTik RouterOS routers (for example CCR-1016) are managed through the
RouterOS SSH CLI on port 22. SSH is on by default, works on RouterOS v6.46+
and v7, and reuses the existing Scrapli `asyncssh` transport and host-key TOFU
policy. RouterOS has no enable/privilege mode, so `enable_secret` is unused.

```text
Driver:    MikroTikRouterOSDriver (app/devices/mikrotik_routeros/driver.py)
Platform:  vendor mikrotik, platform routeros, device type router,
           role edge or core (existing roles), transport ssh (default port 22)

Settings (reused, no new settings):
  NETCOMPLY_SSH_CONNECT_TIMEOUT_SECONDS
  NETCOMPLY_SSH_COMMAND_TIMEOUT_SECONDS

Credentials (credential profile):
  username/password = RouterOS user. Use a dedicated user; read tasks can use
  a read-only group, writes need write and test policy. Passwords are never
  logged. A missing username fails before connecting.

Commands used:
  /system identity print
  /system resource print as-value
  /system routerboard print as-value   (optional; absent on x86/CHR)
  /interface print as-value
  /interface bridge port print as-value  (bridge member ports)
  /interface bridge vlan print as-value  (VLAN member ports)
  /interface vlan print as-value         (VLAN interfaces and parents)
  /interface bonding print as-value      (bond members)
  /interface ethernet monitor <name> once as-value   (speed/duplex, optional)
  /interface print stats as-value       (v7 fallback: /interface ethernet print stats)
  /system health print as-value         (empty list on models without sensors)
  /ip route print as-value
  /ipv6 route print as-value             (optional; IPv6 package present)
  /ipv6 address print as-value           (optional; IPv6 package present)
  /routing rule print as-value           (optional; v7 policy rules)
  /ip arp print as-value
  /ip neighbor print as-value
  /ipv6 neighbor print as-value          (optional; IPv6 packet present)
  /ip firewall filter print as-value
  /ip firewall nat print as-value
  /ip dhcp-server lease print as-value
  /interface bridge host print as-value
  /ip ipsec active-peers print as-value
  /ip service print as-value
  /export                               (never /export show-sensitive)
  Write: /interface set "<name>" disabled=yes|no
         /interface set "<name>" comment="<text>"

Reads (OBSERVE/read/LOW, normalized):
  device.get_facts        name, RouterOS version, board/model, serial,
                          architecture, uptime
  interface.list/get      name, type, admin/oper state, MTU, L2 MTU, MAC,
                          comment as description, speed/duplex; marks the
                          IPv4/IPv6 management-IP interface and every IPv4 or
                          IPv6 default-route interface as is_uplink for shutdown
                          safety (recursive gateways, VRF or routing-table
                          defaults, routes with routing-mark, and default
                          routing-rule interfaces); marks bridge, bridge-VLAN,
                          VLAN, and bond members, their logical interfaces, and
                          WireGuard, PPPoE, LTE, GRE, EoIP, VXLAN, VRRP, IPIP,
                          L2TP, SSTP, OpenVPN, and PPTP interfaces with
                          shutdown_block_reason. If a default-route gateway
                          cannot be resolved to an interface, every interface
                          is marked is_uplink (fail closed)
  system.get_resources    CPU load, memory used/free/total, disk space,
                          uptime, version
  system.get_environment  hardware health sensors (temperature, voltage,
                          current, fan, power) as sensor entries; empty on
                          models without sensors
  routing.get_routes      IPv4 and IPv6 destination, gateway, distance,
                          protocol/flags, comment
  arp.list                IP, MAC, interface, dynamic/complete
  neighbor.list           IPv4 and IPv6 LLDP/MNDP/CDP neighbors
  interface.errors        per-interface rx/tx/CRC error counters from the
                          stats table and one plain interface read (no per-port
                          monitor or topology reads)
  ip.address.list         IPv4 and IPv6 addresses with interface, network,
                          family, dynamic/disabled flags, comment
  firewall.filter.list    filter chain, action, protocol, addresses, ports,
                          interfaces, connection state, counters, comment
  firewall.nat.list       NAT chain, action, protocol, addresses, ports,
                          translation, interfaces, counters, comment
  dhcp.get_bindings       DHCP lease address, MAC/client ID, hostname, server,
                          expiration, state, comment
  bridge.host.list        bridge host MAC, bridge, port, VLAN, local/dynamic
  vpn.ipsec.list          active IPsec peers with remote/local address, state,
                          bytes, uptime
  system.get_services     IP services with port, source address, disabled state
  device.get_config, config.backup  /export output through the redaction path;
                          config backup snapshots for routeros are stored redacted
  config.drift            unified diff between the two most recent stored
                          redacted export snapshots for the device (bounded)
  cli.show                fixed RouterOS read-only command allow-list in
                          cli_policy.py; write verbs, chaining, output modifiers,
                          sensitive export, and monitor without once are rejected

Writes (plan -> approval -> pre-check -> lock -> apply -> verify -> audit):
  interface.shutdown (MEDIUM)      disabled=yes; blocks IPv4/IPv6
                                   management-IP and default-route interfaces,
                                   bridge/VLAN/bond member ports,
                                   bridge/bond/VLAN logical interfaces, and
                                   WAN/tunnel interfaces (WireGuard, PPPoE, LTE,
                                   GRE, EoIP, VXLAN, VRRP, IPIP, L2TP, SSTP,
                                   OpenVPN, PPTP); NO_CHANGE when already
                                   disabled; rollback = no_shutdown
  interface.no_shutdown (MEDIUM)   disabled=no; NO_CHANGE when already up;
                                   rollback = shutdown
  interface.set_description (LOW)  comment="<text>"; NO_CHANGE when the comment
                                   matches; rollback = old comment when set,
                                   otherwise no reliable inverse
  Protected devices block writes. Missing interfaces block at planning.
  RouterOS applies changes immediately (no candidate config or commit step).

RouterOS collection also stores one redacted /export snapshot per sweep
(collection snapshot failures do not fail the interface stage). config.drift
compares the two latest stored snapshots with a bounded unified diff.

Not supported for routeros: cli.diagnostic, config.diff, config.save,
routing/firewall/bridge/VLAN/address/user/reboot/firmware/file writes, and
interactive commands such as monitor without once. cli.show is restricted to
the fixed RouterOS command allow-list.

Error mapping: auth failure -> AUTHENTICATION_FAILED; timeout ->
COMMAND_TIMEOUT; unreachable or host-key failure -> DEVICE_UNREACHABLE;
output with failure:, bad command, syntax error, or no such item ->
COMMAND_REJECTED; missing/unexpected as-value output -> PARSING_FAILED.
Error text is redacted with redact_text.

Status: implemented with RouterOS v6 and v7 `print as-value` fixtures
(tests/unit/test_mikrotik_routeros_driver.py and
integration/test_mikrotik_routeros_ops.py), including IPv6 and tunnel/WAN
shutdown blocks, bridge/VLAN/bond member blocks, recursive, VRF, and policy
default-route protection, inspection reads, fixed cli.show, redacted export
snapshots, and config drift. NOT yet validated against a live CCR-1016; do
that before production use.

---

## 25l. Hikvision and Dahua Cameras and NVRs (HTTPS, read-only)

Hikvision and Dahua cameras and NVRs are monitored read-only over their native
HTTPS APIs. An optional generic ONVIF driver covers other camera brands when
NetBox mapping is explicitly enabled. All drivers use HTTP Digest
authentication, deterministic parsers, and TLS TOFU pinning. Hikvision/Dahua
send GET metadata requests; ONVIF sends only fixed read-only SOAP POST actions
(GetDeviceInformation, GetSystemDateAndTime, GetProfiles). No video, audio,
snapshot, or recording content is fetched, and no camera or NVR write
capability exists.

```text
Drivers:   HikvisionIsapiDriver (camera: app/devices/hikvision/driver.py)
           HikvisionNvrDriver   (NVR subclass, same module)
           DahuaCgiDriver       (camera: app/devices/dahua/driver.py)
           DahuaNvrDriver       (NVR subclass, same module)
Platform:  vendor hikvision / platform isapi, device_type camera, role camera
           vendor dahua / platform dahua, device_type camera, role camera
           vendor hikvision / platform nvr, device_type nvr, role nvr
           vendor dahua / platform nvr, device_type nvr, role nvr
           transport https (default port 443)

Settings:
  NETCOMPLY_HIKVISION_VERIFY_TLS     false by default (TOFU pinning)
  NETCOMPLY_HIKVISION_CA_BUNDLE      optional CA bundle path
  NETCOMPLY_HIKVISION_TIMEOUT_SECONDS 30
  NETCOMPLY_DAHUA_VERIFY_TLS         false by default (TOFU pinning)
  NETCOMPLY_DAHUA_CA_BUNDLE          optional CA bundle path
  NETCOMPLY_DAHUA_TIMEOUT_SECONDS    30
  NETCOMPLY_CAMERA_MAX_CONCURRENT_PER_HOST 1
  NETCOMPLY_CAMERA_RETRY_ATTEMPTS    1
  NETCOMPLY_CAMERA_RETRY_BACKOFF_SECONDS 1.0
  NETCOMPLY_CAMERA_AUTH_FAILURE_COOLDOWN_SECONDS 300
  NETCOMPLY_CAMERA_SWEEP_ENABLED     true
  NETCOMPLY_CAMERA_SWEEP_INTERVAL_SECONDS 3600
  NETCOMPLY_CAMERA_SWEEP_ROLE        empty = all camera and nvr devices
  NETCOMPLY_CAMERA_SWEEP_SITE        empty = all sites
  NETCOMPLY_CAMERA_SWEEP_SCHEDULES_JSON  optional JSON list of named schedules
  NETCOMPLY_CAMERA_SWEEP_JITTER_SECONDS  0 by default; random delay per run
  NETCOMPLY_ONVIF_VERIFY_TLS         false by default (TOFU pinning)
  NETCOMPLY_ONVIF_CA_BUNDLE          optional CA bundle path
  NETCOMPLY_ONVIF_TIMEOUT_SECONDS    30
  NETCOMPLY_CAMERA_ONVIF_IMPORT_ENABLED false by default (opt-in NetBox map)

Credentials (credential profile):
  username/password = dedicated camera read account, sent with HTTP Digest over
  HTTPS (never Basic or plain HTTP). Use a Hikvision Viewer/Operator user or a
  Dahua user with System Info and the needed read permissions. Never log
  credentials or Digest headers. Do not retry a failed 401: both vendors lock
  out accounts after repeated failed logins.
  TLS: self-signed camera certificates are common. Default is SHA-256 X.509
  certificate fingerprint pinning through DeviceHostKey; CA bundle or
  verify=true enforces PKI verification.

Hikvision ISAPI endpoints (GET, XML, bounded 2 MB / 64 streams / 32 storage):
  /ISAPI/System/deviceInfo          model, serial, firmware version/date,
                                    MAC, device name
  /ISAPI/System/status              uptime, device time, CPU/memory use
  /ISAPI/Streaming/channels         configured streams (channel, resolution,
                                    codec, frame rate, bitrate)
  /ISAPI/ContentMgmt/Storage        HDD/SD/NAS storage list
  /ISAPI/Smart/storageDetection     optional health state (ignored when absent)
  /ISAPI/ContentMgmt/record/status  optional recording/track state metadata
  /ISAPI/ContentMgmt/InputProxy/channels  NVR input channel IP/MAC metadata

Dahua CGI endpoints (GET, key=value, bounded 2 MB / 64 streams / 32 storage):
  /cgi-bin/magicBox.cgi?action=getSystemInfoNew (fallback getSystemInfo),
    getDeviceType, getSerialNo, getSoftwareVersion, getHardwareVersion,
    getMachineName
  /cgi-bin/global.cgi?action=getCurrentTime
  /cgi-bin/configManager.cgi?action=getConfig&name=Encode
  /cgi-bin/storageDevice.cgi?action=getDeviceAllInfo
  /cgi-bin/recordManager.cgi?action=getRecordState  optional recording state
  /cgi-bin/configManager.cgi?action=getConfig&name=RemoteDevice  NVR channels

Reads (OBSERVE/read/LOW, no approval; platforms isapi, dahua, nvr):
  device.get_facts        model, serial, firmware/hardware versions, device
                          name, MAC where reported
  camera.get_health       uptime, current time, CPU/memory where reported,
                          storage device count and problem count, health ok or
                          warning; missing fields make health warning only
                          when unread checks report them, not from optional fields
  camera.list_streams     configured channel streams (main/sub on Dahua);
                          configuration only, not proof of live video
  camera.list_storage     SD card/HDD/NAS name, type, status, health, capacity
                          in bytes where reported; empty list when no storage
  camera.get_recording    optional recording state, active tracks, and last
                          recorded time metadata; no recording content
  camera.list_channels    NVR input channels with source IP/MAC metadata for
                          link discovery proposals; no live video
  camera.get_checks       database-only read of the latest stored observation:
                          firmware, TLS certificate expiry, storage health,
                          capacity, retention forecast, streams, recording
                          status, clock drift, CPU/memory, unread data, changes,
                          and NVR/camera impact with upstream context. Thresholds
                          default to 30 days, 10% free, 5 min, 90%, 90%, and
                          7 retention days; they can be overridden per site or
                          device. Returns available=false before any sweep.

NVR support: HikvisionNvrDriver and DahuaNvrDriver are read-only subclasses of
the camera drivers with platform nvr. They use the same ISAPI/CGI endpoints,
capabilities, parsers, and no-write rules. NVR facts record platform nvr; NVR
streams and storage use the same normalized rows. No channel, recording, or
NVR configuration write capability exists.

Shared request guard (`app/devices/base/camera_http.py`): all camera/NVR
drivers use CameraRequestGuard. It limits concurrent requests per host, retries
only transient HTTP 429/502/503/504 and network failures with bounded backoff,
and never retries HTTP 401/403. A failed 401 starts a process-local cooldown and
an async callback stores a database-shared `camera_host_cooldowns` row with an
audit event. Connections check the database cooldown before opening, so another
worker also fails fast instead of retrying bad credentials and locking the
account. Clearing a cooldown is an audited admin action.

Collection evidence and checks: inventory sweeps for camera/NVR devices store
append-only camera_observations rows with normalized health, streams, storage,
recording metadata, channel discovery, deterministic checks_json, unread_json,
retention_json, and changes_json. If health fails with authentication failure,
the sweep stops remaining camera calls for that device. The collector compares
the previous observation to detect changes, forecasts storage exhaustion from
free-space change between the two latest observations, and turns NVR channel
IPs/names into proposed camera links for review; unmatched channels stay orphan
entries. New warning/critical checks create in-app and external alerts; policy
camera findings also alert on open/reopen. GET /api/v1/devices/{id}/impact
reports confirmed links plus latest-topology upstream switch port context. The
camera/NVR schedule supports multiple named JSON schedules with per-schedule
role/site/device type filters and optional jitter; manual sweeps accept
optional device_types, role, site, and device_ids. Unread data is shown in task
results, checks, and the fleet report; unknown data is never shown as healthy.

Writes: none. Privacy masks, lens/PTZ, recording, stream disable, reboot,
firmware, user changes, and NVR channel/recording writes need a separate PRD
decision and safety design. Cameras and NVRs also do not support
interface.list, config backup/diff/save, cli.show, or switch/firewall
capabilities. Collection saves facts and camera evidence and skips the
interface stage for platforms without interface.list.

Error mapping: timeout -> COMMAND_TIMEOUT; TLS/DNS/connection failure ->
DEVICE_UNREACHABLE; 401 -> AUTHENTICATION_FAILED (no retry loop); 403 or
unsupported/disabled endpoint (404/405/501) -> COMMAND_REJECTED with a clear
permission/support message; empty, malformed, oversized, or unrecognized
body -> PARSING_FAILED. Error text is redacted with redact_text.

Status: implemented with sanitized Hikvision XML and Dahua key=value fixtures
(tests/unit/test_camera_drivers.py, tests/unit/test_camera_monitoring.py, and
tests/integration/test_camera_ops.py), including Digest auth, shared request
guard, lockout-safe 401 cooldown, read-only enforcement, deterministic checks,
unread reporting, NVR drivers, camera evidence persistence, NVR impact links,
NetBox camera/NVR import and links, scheduled filters, and permissions.
Integration tests run against test PostgreSQL through migration
`0029_camera_followups`; NetBox NVR/camera link tests pass. Follow-up tests
cover thresholds, retention forecast, change detection, recording/channel
metadata, proposed links, shared cooldown callbacks, ONVIF fixed read actions,
multiple schedules, fleet health, history, and reports. NOT yet validated
against real Hikvision, Dahua, ONVIF cameras, or NVRs; live lab validation is
blocked because no lab devices or credentials are available.

### Lab validation checklist (pending, blocked 2026-12-22)

- [ ] Use a dedicated read-only camera/NVR account for each vendor; confirm the
      account gets no write permission and record model and firmware versions.
- [ ] Verify TOFU certificate fingerprint pinning, then CA-bundle or verify=true
      validation, and confirm certificate expiry is stored and reported.
- [ ] Run facts, health, streams, storage, recording, and one checks sweep.
      Confirm checks match device evidence and missing fields stay unknown/unread.
- [ ] Confirm Hikvision/Dahua send only GET metadata requests, and ONVIF sends
      only the fixed read SOAP actions; no video, audio, snapshot, recording
      content, PUT/PATCH/DELETE, or camera/NVR writes.
- [ ] Confirm one failed 401 starts a cooldown visible in /api/v1/cameras/cooldowns
      and later calls do not retry or lock the account; confirm 403 and
      unsupported endpoints report clearly.
- [ ] Verify multiple scheduled sweeps with jitter, manual selected-device
      sweeps, and fleet health/CSV export cover only the selected devices.
- [ ] Verify NVR channel discovery creates proposed links, confirm/dismiss works,
      orphan channels appear, and /devices/{id}/impact plus upstream port context
      are correct. Check site/device threshold overrides and change history.
- [ ] Optional ONVIF: enable NETCOMPLY_CAMERA_ONVIF_IMPORT_ENABLED, import one
      non-Hikvision/Dahua camera, and confirm facts, clock, profiles, and unread
      reporting. Record any service path differences from /onvif/media_service.
- [ ] Record date, operator, device models/firmware, results, and any deviations
      in this section and the goal progress log.

---

## 26. UI Relationship

The device inventory and task views represented in:

```text
.\designs\mockups
```

must display normalized device information.

The frontend should not need to understand the difference between Cisco raw CLI and future vendor API output.

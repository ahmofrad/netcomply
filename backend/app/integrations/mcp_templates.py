"""Curated Outbound MCP connector blueprints for multi-vendor ('etc.') tools."""

from __future__ import annotations

from typing import Any

MCP_CONNECTOR_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "netbox",
        "name": "netbox",
        "title": "NetBox CMDB & IPAM",
        "category": "CMDB / Inventory",
        "description": (
            "Query rack elevations, IP prefixes, VRFs, circuits, and import switch/router/firewall "
            "inventory directly from NetBox."
        ),
        "default_url": "https://netbox.internal:8443/mcp",
        "suggested_allowed_tools": [
            "netbox_device_by_role",
            "netbox_device_full",
            "netbox_rack_inventory",
            "netbox_search_ip",
        ],
    },
    {
        "id": "librenms",
        "name": "librenms",
        "title": "LibreNMS Multi-Vendor SNMP Monitor",
        "category": "Monitoring / SNMP",
        "description": (
            "Monitor interface bandwidth, SNMP alerts, BGP/OSPF state, and sensors across "
            "MikroTik, Juniper, Arista, Linux, UPS, and wireless APs."
        ),
        "default_url": "https://librenms-mcp.internal:8443/mcp",
        "suggested_allowed_tools": [
            "librenms_list_alerts",
            "librenms_get_device_ports",
            "librenms_get_bgp_sessions",
            "librenms_get_health_sensors",
        ],
    },
    {
        "id": "zabbix",
        "name": "zabbix",
        "title": "Zabbix / PRTG Infrastructure Alerts",
        "category": "Monitoring / Observability",
        "description": (
            "Correlate active triggers, link flaps, latency probes, and host availability across "
            "firewalls, servers, and branch links."
        ),
        "default_url": "https://zabbix-mcp.internal:8443/mcp",
        "suggested_allowed_tools": [
            "zabbix_active_problems",
            "zabbix_host_status",
            "zabbix_interface_metrics",
        ],
    },
    {
        "id": "nornir-ansible",
        "name": "multi-vendor-cli",
        "title": "Ansible / Nornir Multi-Vendor Bridge",
        "category": "Multi-Vendor ('etc.') Automation",
        "description": (
            "Expose read-only operational queries for additional platforms (MikroTik RouterOS, "
            "Juniper Junos, Arista EOS, Palo Alto PAN-OS) through schema-pinned MCP tools."
        ),
        "default_url": "https://nornir-mcp.internal:8443/mcp",
        "suggested_allowed_tools": [
            "mikrotik_get_interfaces",
            "mikrotik_get_routes",
            "junos_get_bgp_summary",
            "eos_get_mlag_status",
        ],
    },
]

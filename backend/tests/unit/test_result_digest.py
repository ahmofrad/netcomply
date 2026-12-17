"""Summarizer digest shape tests (runner._digest_result_item).

The chat summarizer must receive EXACT aggregates computed from the full
result, not just a capped sample — otherwise "how many policies lack an
Antivirus profile" is unanswerable without hallucination.
"""

from __future__ import annotations

from app.execution.runner import _digest_result_item


def _firewall_policy(idx: int, **overrides) -> dict:
    base = {
        "policy_id": idx,
        "name": f"policy-{idx}",
        "status": "enable",
        "action": "accept",
        "src_interfaces": ["any"],
        "dst_interfaces": ["any"],
        "src_addresses": ["all"],
        "dst_addresses": ["all"],
        "services": ["ALL"],
        "schedule": "always",
        "nat": "enable",
        "log_traffic": "disable",
        "utm_status": "",
        "av_profile": "",
        "ips_sensor": "",
        "webfilter_profile": "",
        "application_list": "",
        "ssl_ssh_profile": "",
    }
    base.update(overrides)
    return base


def test_firewall_policies_digest_carries_exact_utm_aggregates():
    policies = [
        # UTM off entirely.
        _firewall_policy(1),
        # UTM on but no AV profile.
        _firewall_policy(2, utm_status="enable", webfilter_profile="wf-default"),
        # AV attached.
        _firewall_policy(3, utm_status="enable", av_profile="default"),
        # Legacy profile on.
        _firewall_policy(4, utm_status="enable", av_profile="legacy-av"),
    ]
    item = _digest_result_item("firewall_policies", "SUCCESS", {"firewall_policies": policies})

    data = item["firewall_policies"]
    # Full count even though the sample is capped.
    assert data["count"] == 4
    # Exact aggregates over the FULL result.
    assert data["missing_av_profile"] == 2
    assert data["missing_av_policy_ids"] == [1, 2]
    assert data["by_utm_status"] == {"enable": 3}
    assert data["by_av_profile"] == {"default": 1, "legacy-av": 1}
    # Detail rows for EXACTLY the policies without AV — so "show them in a
    # table" never pulls mixed rows from an unfiltered sample.
    missing = data["missing_av_policies"]
    assert [p["policy_id"] for p in missing] == [1, 2]
    assert missing[0]["name"] == "policy-1"
    assert missing[0]["action"] == "accept"
    assert missing[1]["utm_status"] == "enable"
    # No unfiltered sample in the digest — aggregates + missing_av_policies
    # answer "how many" and "which" without blowing the summarizer's budget.
    assert "sample" not in data


def test_firewall_policies_digest_sample_is_capped_but_count_is_full():
    policies = [_firewall_policy(i) for i in range(40)]
    item = _digest_result_item("firewall_policies", "SUCCESS", {"firewall_policies": policies})
    data = item["firewall_policies"]
    assert data["count"] == 40
    assert data["missing_av_profile"] == 40
    assert len(data["missing_av_policy_ids"]) == 40
    assert len(data["missing_av_policies"]) == 40


def test_firewall_policies_digest_missing_av_rows_are_capped_but_count_is_full():
    policies = [_firewall_policy(i) for i in range(150)]
    item = _digest_result_item("firewall_policies", "SUCCESS", {"firewall_policies": policies})
    data = item["firewall_policies"]
    # Aggregates always reflect the full result...
    assert data["missing_av_profile"] == 150
    assert len(data["missing_av_policy_ids"]) == 150
    # ...while the detail rows are budget-capped for the summarizer.
    assert len(data["missing_av_policies"]) == 100


def test_digest_list_types_still_cap_generic_lists():
    item = _digest_result_item("vlans", "SUCCESS", {"vlans": [{"id": i} for i in range(30)]})
    assert item["vlans_count"] == 30
    assert len(item["vlans"]) == 25


def test_digest_mac_arp_routing_neighbors_and_redacts_logs():
    mac = _digest_result_item(
        "mac_entries",
        "SUCCESS",
        {"mac_entries": [{"mac_address": "84b8.02aa.bb01", "vlan_id": 100, "port": "Gi1/0/1"}]},
    )
    assert mac["mac_entries_count"] == 1
    assert mac["vlans"] == [100]
    assert mac["ports"] == ["Gi1/0/1"]

    rn = _digest_result_item(
        "routing_neighbors",
        "SUCCESS",
        {
            "neighbors": [
                {"protocol": "bgp", "neighbor_id": "10.0.0.1", "state": "Established"},
                {"protocol": "bgp", "neighbor_id": "10.0.0.2", "state": "Active"},
            ]
        },
    )
    assert rn["neighbors_count"] == 2
    assert len(rn["unhealthy_neighbors"]) == 1
    assert rn["unhealthy_neighbors"][0]["neighbor_id"] == "10.0.0.2"

    logs = _digest_result_item(
        "logs",
        "SUCCESS",
        {"logs": [{"severity": "3", "message": "snmp-server community secret123"}]},
    )
    assert logs["logs_count"] == 1
    assert "secret123" not in logs["logs"][0]["message"]


def test_followup_evidence_and_session_results_digest():
    import uuid as _uuid
    from types import SimpleNamespace

    from app.ai.digests import build_followup_evidence, build_session_results_digest

    dev_id = _uuid.uuid4()
    row = SimpleNamespace(
        device_id=dev_id,
        result_type="arp_entries",
        status="SUCCESS",
        result_json={
            "arp_entries": [{"ip_address": "10.10.1.21", "mac_address": "84b8.02aa.bb01"}]
        },
    )
    ev = build_followup_evidence([row], {dev_id: "SW-CORE-01"}, round_index=0)
    assert ev["round"] == 0
    assert ev["items"][0]["hostname"] == "SW-CORE-01"
    assert ev["items"][0]["arp_entries"][0]["mac_address"] == "84b8.02aa.bb01"

    task = SimpleNamespace(
        id=_uuid.uuid4(),
        task_type="OBSERVE",
        status="SUCCESS",
        original_prompt="Check ARP",
    )
    sess_digest = build_session_results_digest([(task, [row])], {dev_id: "SW-CORE-01"})
    assert len(sess_digest) == 1
    assert sess_digest[0]["devices"][0]["hostname"] == "SW-CORE-01"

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
    item = _digest_result_item(
        "firewall_policies", "SUCCESS", {"firewall_policies": policies}
    )

    data = item["firewall_policies"]
    # Full count even though the sample is capped.
    assert data["count"] == 4
    # Exact aggregates over the FULL result.
    assert data["missing_av_profile"] == 2
    assert data["missing_av_policy_ids"] == [1, 2]
    assert data["by_utm_status"] == {"enable": 3}
    assert data["by_av_profile"] == {"default": 1, "legacy-av": 1}
    # Sample rows keep the profile fields so "which" questions are answerable.
    assert data["sample"][2]["av_profile"] == "default"
    assert data["sample"][0]["policy_id"] == 1


def test_firewall_policies_digest_sample_is_capped_but_count_is_full():
    policies = [_firewall_policy(i) for i in range(40)]
    item = _digest_result_item(
        "firewall_policies", "SUCCESS", {"firewall_policies": policies}
    )
    data = item["firewall_policies"]
    assert data["count"] == 40
    assert data["missing_av_profile"] == 40
    assert len(data["missing_av_policy_ids"]) == 40
    assert len(data["sample"]) <= 25


def test_digest_list_types_still_cap_generic_lists():
    item = _digest_result_item("vlans", "SUCCESS", {"vlans": [{"id": i} for i in range(30)]})
    assert item["vlans_count"] == 30
    assert len(item["vlans"]) == 25

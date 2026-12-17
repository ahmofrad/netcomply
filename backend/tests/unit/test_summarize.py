"""Result summarization tests (DEVICE_DRIVERS.md §9: AI summarizes parsed
results only)."""

from __future__ import annotations

import json

import httpx
import pytest

from app.ai.providers.mock import MockAIProvider
from app.ai.providers.openai import OpenAIProvider
from app.ai.service import AIService
from app.core.config import get_settings
from app.core.errors import NetcomplyError


@pytest.mark.asyncio
async def test_mock_summary_counts_interfaces():
    summary = await MockAIProvider().summarize(
        "show down ports",
        {
            "devices": [
                {
                    "hostname": "SW-HQ-01",
                    "results": [
                        {
                            "result_type": "interfaces",
                            "status": "SUCCESS",
                            "interfaces": {
                                "count": 2,
                                "sample": [{"short_name": "Gi1/0/15"}, {"short_name": "Gi1/0/23"}],
                            },
                        }
                    ],
                }
            ]
        },
    )
    assert "2 matching interface(s) on SW-HQ-01" in summary


@pytest.mark.asyncio
async def test_mock_summary_users():
    summary = await MockAIProvider().summarize(
        "show admin users",
        {
            "devices": [
                {
                    "hostname": "SW-LAB-01",
                    "results": [
                        {"result_type": "users", "status": "SUCCESS", "users": [{"username": "a"}]}
                    ],
                }
            ]
        },
    )
    assert "1 local account(s) on SW-LAB-01" in summary


@pytest.mark.asyncio
async def test_mock_summary_empty():
    summary = await MockAIProvider().summarize("q", {"devices": []})
    assert summary == "The task completed with no results."


@pytest.mark.asyncio
async def test_mock_summary_firewall_missing_av():
    """Deterministic fallback answers the AV-coverage question exactly."""
    summary = await MockAIProvider().summarize(
        "which policies lack antivirus",
        {
            "devices": [
                {
                    "hostname": "FW-HQ-01",
                    "results": [
                        {
                            "result_type": "firewall_policies",
                            "status": "SUCCESS",
                            "firewall_policies": {
                                "count": 701,
                                "by_utm_status": {"enable": 12},
                                "by_av_profile": {"default": 10},
                                "missing_av_profile": 691,
                                "missing_av_policy_ids": [960, 958],
                                "sample": [],
                            },
                        }
                    ],
                }
            ]
        },
    )
    assert "691 of 701 firewall policies on FW-HQ-01" in summary
    assert "no Antivirus profile" in summary


@pytest.mark.asyncio
async def test_mock_summary_firewall_missing_av_renders_filtered_table():
    """When the question asks to SHOW the policies, the deterministic
    fallback renders a markdown table of exactly the no-AV rows — never
    the unfiltered sample."""
    summary = await MockAIProvider().summarize(
        "find all the policies that don't have Antivirus and show them in a table",
        {
            "devices": [
                {
                    "hostname": "FW-HQ-01",
                    "results": [
                        {
                            "result_type": "firewall_policies",
                            "status": "SUCCESS",
                            "firewall_policies": {
                                "count": 4,
                                "by_utm_status": {"enable": 3},
                                "by_av_profile": {"default": 2},
                                "missing_av_profile": 2,
                                "missing_av_policy_ids": [960, 20],
                                "missing_av_policies": [
                                    {
                                        "policy_id": 960,
                                        "name": "",
                                        "action": "deny",
                                        "status": "enable",
                                        "utm_status": "",
                                        "av_profile": "",
                                    },
                                    {
                                        "policy_id": 20,
                                        "name": "guest-out",
                                        "action": "accept",
                                        "status": "enable",
                                        "utm_status": "enable",
                                        "av_profile": "",
                                    },
                                ],
                                "sample": [],
                            },
                        }
                    ],
                }
            ]
        },
    )
    assert "2 of 4 firewall policies on FW-HQ-01" in summary
    assert "| Policy ID | Name |" in summary
    assert "| 960 |" in summary
    assert "| 20 | guest-out | accept |" in summary


@pytest.mark.asyncio
async def test_openai_summary_via_mock_transport(monkeypatch):
    monkeypatch.setenv("NETCOMPLY_AI_API_KEY", "test-key")
    monkeypatch.setenv("NETCOMPLY_AI_BASE_URL", "https://ai.test/v1")
    get_settings.cache_clear()

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "Two interfaces are down."}}]}
        )

    provider = OpenAIProvider(transport=httpx.MockTransport(handler))
    summary = await provider.summarize("show down ports", {"devices": []})
    assert summary == "Two interfaces are down."
    # Plain-text response (no JSON mode); token budget fits a ~23-row table.
    assert "response_format" not in captured["body"]
    assert captured["body"]["max_tokens"] == 1500
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_openai_summary_prompt_requires_requested_table(monkeypatch):
    """The system prompt must force a table built from missing_av_policies
    when the operator asks for one (regression: LLM answered the count and
    stopped)."""
    monkeypatch.setenv("NETCOMPLY_AI_API_KEY", "test-key")
    monkeypatch.setenv("NETCOMPLY_AI_BASE_URL", "https://ai.test/v1")
    get_settings.cache_clear()

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = OpenAIProvider(transport=httpx.MockTransport(handler))
    await provider.summarize("show them in a table", {"devices": []})
    system = captured["body"]["messages"][0]["content"]
    assert "missing_av_policies" in system
    assert "MUST include a markdown table" in system
    get_settings.cache_clear()


def test_shrink_digest_keeps_aggregates_drops_rows():
    from app.ai.providers.openai import _shrink_digest

    digest = {
        "devices": [
            {
                "hostname": "FW-HQ-01",
                "results": [
                    {
                        "result_type": "firewall_policies",
                        "status": "SUCCESS",
                        "firewall_policies": {
                            "count": 705,
                            "missing_av_profile": 23,
                            "missing_av_policy_ids": [960, 958],
                            "missing_av_policies": [{"policy_id": 960}],
                        },
                    },
                    {
                        "result_type": "interfaces",
                        "status": "SUCCESS",
                        "interfaces": {"count": 48, "sample": [{"short_name": "Gi1/0/1"}]},
                    },
                ],
            }
        ]
    }
    shrunk = _shrink_digest(digest)
    fw = shrunk["devices"][0]["results"][0]["firewall_policies"]
    assert fw["count"] == 705
    assert fw["missing_av_profile"] == 23
    assert fw["missing_av_policy_ids"] == [960, 958]
    # Row-level fields are dropped; the result is valid and small.
    assert "missing_av_policies" not in fw
    ifaces = shrunk["devices"][0]["results"][1]["interfaces"]
    assert ifaces["count"] == 48
    assert "sample" not in ifaces
    json.dumps(shrunk)  # must remain serializable


@pytest.mark.asyncio
async def test_openai_summary_http_error_raises(monkeypatch):
    monkeypatch.setenv("NETCOMPLY_AI_API_KEY", "test-key")
    monkeypatch.setenv("NETCOMPLY_AI_BASE_URL", "https://ai.test/v1")
    get_settings.cache_clear()

    provider = OpenAIProvider(
        transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom"))
    )
    with pytest.raises(NetcomplyError) as exc:
        await provider.summarize("q", {"devices": []})
    assert exc.value.code.value == "AI_PROVIDER_ERROR"
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_mock_summary_synthesizes_followup_rounds_and_mac_entries():
    summary = await MockAIProvider().summarize(
        "Where is IP 10.10.1.21?",
        {
            "devices": [
                {
                    "hostname": "SW-CORE-01",
                    "results": [
                        {
                            "result_type": "arp_entries",
                            "status": "SUCCESS",
                            "arp_entries_count": 1,
                        }
                    ],
                }
            ],
            "followup_rounds": [
                {
                    "round": 1,
                    "devices": [
                        {
                            "hostname": "SW-ACCESS-01",
                            "results": [
                                {
                                    "result_type": "mac_entries",
                                    "status": "SUCCESS",
                                    "mac_entries_count": 1,
                                    "mac_entries": [
                                        {
                                            "mac_address": "84b8.02aa.bb01",
                                            "vlan_id": 100,
                                            "port": "Gi1/0/1",
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        },
    )
    assert "1 ARP entry/entries on SW-CORE-01" in summary
    assert "Follow-up round 1:" in summary
    assert "84b8.02aa.bb01 on Gi1/0/1" in summary


@pytest.mark.asyncio
async def test_service_summarize_passes_through(monkeypatch):
    service = AIService(provider=MockAIProvider())
    out = await service.summarize("q", {"devices": []})
    assert "no results" in out

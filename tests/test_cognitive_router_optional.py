from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from agent_framework.routing.cognitive_router import CognitiveEnterpriseRouter, CognitiveRouter
from agent_framework.routing.models import RouteDecision


ROOT = Path(__file__).resolve().parents[1]
ROUTING = ROOT / "templates/agent_template_backend/config/routing.yaml"
POLICIES = ROOT / "templates/agent_template_backend/config/tool_policies.yaml"


def test_cognitive_router_is_opt_in_and_preserves_agent_intent():
    decision = RouteDecision(
        route="support_agent",
        agent="support_agent",
        intent="diagnosticar",
        method="keyword",
    )
    planned = asyncio.run(
        CognitiveRouter().plan(
            {"user_text": "Revise o diagnóstico até cumprir os critérios"},
            decision,
        )
    )
    assert planned.agent == decision.agent
    assert planned.intent == decision.intent
    assert planned.metadata["cognitive"]["protocol"] == "loop_validation"


def test_cognitive_router_selects_fanout_from_validated_multi_intent_plan():
    decision = RouteDecision(
        route="billing_agent",
        agent="billing_agent",
        intent="compare_invoice_plan",
        method="keyword",
        metadata={
            "multi_intent_plan": {
                "operations": [
                    {"agent": "billing_agent", "intent": "consultar_fatura"},
                    {"agent": "product_agent", "intent": "consultar_plano"},
                ]
            }
        },
    )
    planned = asyncio.run(CognitiveRouter().plan({"user_text": "compare"}, decision))
    cognitive = planned.metadata["cognitive"]
    assert cognitive["protocol"] == "specialist_fanout"
    assert cognitive["delegate_agents"] == ["billing_agent", "product_agent"]


def test_cognitive_router_marks_transactional_plan_as_approval_gated():
    decision = RouteDecision(
        route="orders_agent",
        agent="orders_agent",
        intent="solicitar_devolucao",
        method="keyword",
        mcp_tools=["solicitar_devolucao"],
    )
    planned = asyncio.run(
        CognitiveRouter().plan(
            {"user_text": "devolver PED-1001", "transaction_status": "AWAITING_CONFIRMATION"},
            decision,
        )
    )
    cognitive = planned.metadata["cognitive"]
    assert cognitive["protocol"] == "transactional_workflow"
    assert cognitive["approval_required"] is True


def test_legacy_enterprise_router_does_not_create_cognitive_metadata():
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(ROUTING),
        TOOL_POLICIES_PATH=str(POLICIES),
        ENABLE_LLM_ROUTER=False,
        ENABLE_ROUTE_STICKINESS=False,
    )
    from agent_framework.routing.enterprise_router import EnterpriseRouter

    route = asyncio.run(
        EnterpriseRouter(settings).route({"user_text": "quero minha fatura"})
    )
    assert "cognitive" not in (route.metadata or {})


def test_cognitive_enterprise_router_is_explicit_code_level_opt_in():
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(ROUTING),
        TOOL_POLICIES_PATH=str(POLICIES),
        ENABLE_LLM_ROUTER=False,
        ENABLE_ROUTE_STICKINESS=False,
    )
    route = asyncio.run(
        CognitiveEnterpriseRouter(settings, cognitive_router=CognitiveRouter()).route(
            {"user_text": "quero minha fatura"}
        )
    )
    assert route.agent == "billing_agent"
    assert route.metadata["cognitive"]["protocol"] in {"direct_response", "transactional_workflow"}

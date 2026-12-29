"""Offline examples for the optional Cognitive Router.

The examples use the real EnterpriseRouter contract but no LLM, MCP or write
operation. They demonstrate how topology planning is added without changing
agent routing or transaction ownership.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agent_framework.routing.cognitive_router import CognitiveEnterpriseRouter, CognitiveRouter
from agent_framework.routing.models import RouteDecision


def _settings():
    return SimpleNamespace(
        ROUTING_CONFIG_PATH="Tuning-Performance/Cognitive_Router/agent_template_backend/config/routing.yaml",
        TOOL_POLICIES_PATH="Tuning-Performance/Cognitive_Router/agent_template_backend/config/tool_policies.yaml",
        ENABLE_LLM_ROUTER=False,
        ENABLE_ROUTE_STICKINESS=False,
        ROUTE_STICKINESS_SEMANTIC=False,
    )


async def main():
    cognitive = CognitiveRouter(semantic=False)
    examples = [
        (
            "telecom-fanout",
            {"user_text": "Compare minha fatura com meu plano", "available_agents": ["billing_agent", "product_agent"]},
            RouteDecision(
                route="billing_agent", agent="billing_agent", intent="compare_invoice_plan",
                method="keyword", metadata={"multi_intent_plan": {"operations": [
                    {"agent": "billing_agent", "intent": "consultar_fatura"},
                    {"agent": "product_agent", "intent": "consultar_plano"},
                ]}},
            ),
        ),
        (
            "retail-transaction",
            {"user_text": "Quero devolver o pedido PED-1001", "transaction_status": "COLLECTING_PARAMETERS"},
            RouteDecision(
                route="orders_agent", agent="orders_agent", intent="solicitar_devolucao",
                method="keyword", mcp_tools=["solicitar_devolucao"],
            ),
        ),
        (
            "research-loop",
            {"user_text": "Revise o diagnóstico até cumprir os critérios"},
            RouteDecision(route="support_agent", agent="support_agent", intent="diagnosticar", method="keyword"),
        ),
    ]
    for name, state, decision in examples:
        planned = await cognitive.plan(state, decision)
        print(name, planned.metadata["cognitive"])


if __name__ == "__main__":
    asyncio.run(main())

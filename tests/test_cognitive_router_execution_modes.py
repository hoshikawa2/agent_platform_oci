from types import SimpleNamespace

import pytest

from agent_framework.routing.cognitive_router import (
    CognitiveCompiler,
    CognitiveRouter,
)
from agent_framework.routing.models import RouteDecision


def decision(**kwargs):
    values = {
        "route": "orders_agent",
        "agent": "orders_agent",
        "intent": "consultar_pedido",
        "method": "keyword",
        "mcp_tools": [],
        "metadata": {},
    }
    values.update(kwargs)
    return RouteDecision(**values)


@pytest.mark.asyncio
async def test_bounded_mode_preserves_legacy_shape():
    router = CognitiveRouter(execution_mode="bounded")
    result = await router.plan({"user_text": "consulte meu pedido"}, decision())
    cognitive = result.metadata["cognitive"]
    assert cognitive["execution_mode"] == "bounded"
    assert "compiled_execution" not in cognitive
    assert result.agent == "orders_agent"


@pytest.mark.asyncio
async def test_dynamic_mode_compiles_registered_executor():
    router = CognitiveRouter(execution_mode="dynamic")
    result = await router.plan(
        {"user_text": "Compare minha fatura com meu plano"},
        decision(
            intent="comparar_fatura_plano",
            metadata={
                "multi_intent_plan": {
                    "operations": [
                        {"agent": "billing_agent", "intent": "consultar_fatura"},
                        {"agent": "product_agent", "intent": "consultar_plano"},
                    ]
                }
            },
        ),
    )
    cognitive = result.metadata["cognitive"]
    assert cognitive["execution_mode"] == "dynamic"
    assert cognitive["compiled_execution"]["entrypoint"] == "supervisor_agent"
    assert cognitive["compiled_execution"]["max_parallel"] == 4


def test_compiler_rejects_unregistered_protocol():
    compiler = CognitiveCompiler(builders={"direct_response": ("agent", 1, 1)})
    with pytest.raises(ValueError, match="sem executor registrado"):
        compiler.compile(
            # The minimal object keeps the test focused on the compiler contract.
            SimpleNamespace(protocol_id="unknown",),
            decision(),
        )


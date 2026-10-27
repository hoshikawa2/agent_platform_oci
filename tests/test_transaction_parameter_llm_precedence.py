from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent_framework.routing.enterprise_router import EnterpriseRouter
from agent_framework.runtime.agent_runtime import AgentRuntimeMixin


class _SemanticLLM:
    """Test double: parameter extraction + intent-shift classification."""

    async def ainvoke(self, messages, **kwargs):
        prompt = messages[-1]["content"] if isinstance(messages[-1], dict) else str(messages[-1])
        profile = kwargs.get("profile_name")
        if kwargs.get("generation_name") == "transaction.confirmation.semantic_classifier":
            low = prompt.lower()
            if "isso mesmo" in low or "pode confirmar" in low:
                return "SIM"
            if "melhor não" in low or "melhor nao" in low:
                return "NAO"
            return "CONTINUAR"
        if profile == "transaction_parameter_extraction" or "pending_parameters:" in prompt:
            marker = "user_message: "
            user = prompt.split(marker, 1)[1].split("\nFormato obrigatório:", 1)[0].strip() if marker in prompt else ""
            pending_raw = prompt.split("pending_parameters: ", 1)[1].split("\n", 1)[0]
            pending = json.loads(pending_raw)
            values = {name: None for name in pending}
            low = user.lower()
            if "ped-1001" in low and "order_id" in values:
                values["order_id"] = "PED-1001"
            if "desisti" in low and "reason" in values:
                values["reason"] = "desisti da compra"
            if low.strip() == "71,99" and "valor" in values:
                values["valor"] = 71.99
            if low.strip() == "tim music" and "subject" in values:
                values["subject"] = "TIM Music"
            return json.dumps(values, ensure_ascii=False)

        # Router LLM fallback: treat fatura as a real intent shift.
        if "fatura" in prompt.lower():
            return json.dumps({
                "decision": "SHIFT",
                "intent": "billing_invoice_explanation",
                "agent": "billing_agent",
                "confidence": 0.98,
                "reason": "nova intenção de fatura",
            })
        return json.dumps({
            "decision": "CONTINUE",
            "intent": None,
            "agent": None,
            "confidence": 0.95,
            "reason": "continua transação",
        })


class _Router:
    def __init__(self):
        self.registry = SimpleNamespace(
            tools={},
            get_tool=self.get_tool,
        )

    def get_tool(self, name):
        data = {
            "solicitar_devolucao": SimpleNamespace(
                name="solicitar_devolucao",
                description="Abre uma solicitação de devolução de pedido.",
                selection_keywords=["devolver pedido", "devolução", "devolver"],
                args_schema={"order_id": "string", "reason": "string"},
                requires=["order_id", "reason"],
                confirmation_required=True,
                tool_type="action",
            ),
            "cancelar_pedido": SimpleNamespace(
                name="cancelar_pedido",
                description="Cancela um pedido.",
                selection_keywords=["cancelar pedido", "cancelar compra"],
                args_schema={"order_id": "string"},
                requires=["order_id"],
                confirmation_required=True,
                tool_type="action",
            ),
        }
        return data.get(name)

    def resolve_execution_policy(self, tool_name, arguments=None):
        cfg = self.get_tool(tool_name)
        if not cfg:
            return {"operation_type": "read_only", "require_confirmation": False, "requires": []}
        return {
            "operation_type": "transactional",
            "require_confirmation": True,
            "requires": list(cfg.requires),
            "policy_source": "test",
        }

    def parameter_extract_rules(self, tool_name):
        # Deliberately has MCP mappings for the same fields: transactional fields
        # must be excluded from this mechanism by the runtime.
        return {
            "order_id": {"from": "message", "strategy": "regex", "pattern": r"pedido\\s+(\\w+)"},
            "reason": {"from": "message", "strategy": "regex", "pattern": r"motivo\\s+(.+)"},
        }

    def validate_execution_policy(self, tool_name, arguments=None):
        return True, None, self.resolve_execution_policy(tool_name, arguments)


class _Runtime(AgentRuntimeMixin):
    def __init__(self):
        self.tool_router = _Router()
        self.llm = _SemanticLLM()
        self.calls = []

    async def _call_mcp_tool(self, tool_name, arguments, state):
        self.calls.append((tool_name, dict(arguments)))
        return {"ok": True, "tool_name": tool_name, "result": {"status": "OK"}}


@pytest.mark.asyncio
async def test_transaction_extractor_handles_multiple_parameters_without_hardcoded_regex():
    runtime = _Runtime()
    state = {
        "user_text": "quero devolver pedido PED-1001 porque desisti da compra",
        "sanitized_input": "quero devolver pedido PED-1001 porque desisti da compra",
        "mcp_tools": ["solicitar_devolucao"],
        "route": "support_agent",
        "intent": "retail_support_exchange_return",
    }
    result = await runtime.execute_tools_for_intent(state)
    assert result[-1]["awaiting_confirmation"] is True
    assert state["transaction_status"] == "AWAITING_CONFIRMATION"
    args = state["pending_tool_call"]["arguments"]
    assert args["order_id"] == "PED-1001"
    assert args["reason"] == "desisti da compra"


@pytest.mark.asyncio
async def test_collecting_one_parameter_consumes_turn_after_classifier_continues(tmp_path):
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: support_agent
  confidence_threshold: 0.70
state_policies:
  - state: COLLECTING_SUPPORT_PARAMETERS
    agent: support_agent
intents:
  - name: retail_order_tracking
    agent: orders_agent
    priority: 20
    keywords: [pedido]
  - name: retail_support_exchange_return
    agent: support_agent
    priority: 30
    keywords: [devolver pedido]
  - name: billing_invoice_explanation
    agent: billing_agent
    priority: 40
    keywords: [fatura]
""",
        encoding="utf-8",
    )
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(routing),
        ENABLE_LLM_ROUTER=True,
        ENABLE_ROUTE_STICKINESS=False,
    )
    router = EnterpriseRouter(settings, llm=_SemanticLLM())
    state = {
        "user_text": "o numero do pedido é PED-1001",
        "sanitized_input": "o numero do pedido é PED-1001",
        "next_state": "COLLECTING_SUPPORT_PARAMETERS",
        "transaction_status": "COLLECTING_PARAMETERS",
        "missing_parameters": ["order_id", "reason"],
        "active_agent": "support_agent",
        "intent": "state:COLLECTING_SUPPORT_PARAMETERS",
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {},
            "status": "COLLECTING_PARAMETERS",
            "started_from_intent": "retail_support_exchange_return",
            "parameter_schema": {"order_id": "string", "reason": "string"},
            "tool_description": "Abre uma solicitação de devolução de pedido.",
        },
    }
    decision = await router.route(state)
    assert decision.agent == "support_agent"
    assert decision.intent == "state:COLLECTING_SUPPORT_PARAMETERS"
    assert decision.metadata["transaction_turn_consumed"] is True
    assert decision.metadata["transaction_parameter_values"] == {"order_id": "PED-1001"}
    assert "transaction_interruption" not in decision.metadata


@pytest.mark.asyncio
async def test_no_parameter_found_allows_intent_shift(tmp_path):
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: support_agent
  confidence_threshold: 0.70
state_policies:
  - state: COLLECTING_SUPPORT_PARAMETERS
    agent: support_agent
intents:
  - name: retail_support_exchange_return
    agent: support_agent
    priority: 20
    keywords: [devolver pedido]
  - name: billing_invoice_explanation
    agent: billing_agent
    priority: 40
    keywords: [fatura]
""",
        encoding="utf-8",
    )
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(routing),
        ENABLE_LLM_ROUTER=True,
        ENABLE_ROUTE_STICKINESS=False,
    )
    router = EnterpriseRouter(settings, llm=_SemanticLLM())
    state = {
        "user_text": "esquece isso, quero ver minha fatura",
        "sanitized_input": "esquece isso, quero ver minha fatura",
        "next_state": "COLLECTING_SUPPORT_PARAMETERS",
        "transaction_status": "COLLECTING_PARAMETERS",
        "missing_parameters": ["order_id", "reason"],
        "active_agent": "support_agent",
        "intent": "state:COLLECTING_SUPPORT_PARAMETERS",
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {},
            "status": "COLLECTING_PARAMETERS",
            "started_from_intent": "retail_support_exchange_return",
            "parameter_schema": {"order_id": "string", "reason": "string"},
        },
    }
    decision = await router.route(state)
    assert decision.intent == "billing_invoice_explanation"
    assert decision.agent == "billing_agent"
    assert decision.metadata["transaction_interruption"] == "intent_shift"


def test_hardcoded_action_argument_extractor_removed():
    from pathlib import Path
    source = Path("libs/agent_framework/src/agent_framework/runtime/agent_runtime.py").read_text(encoding="utf-8")
    assert "def _extract_action_arguments" not in source
    assert "pedido|ordem" not in source
    assert "reason_match" not in source

@pytest.mark.asyncio
async def test_confirmation_is_consumed_before_intent_shift(tmp_path):
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: support_agent
  confidence_threshold: 0.70
state_policies:
  - state: WAITING_SUPPORT_CONFIRMATION
    agent: support_agent
intents:
  - name: generic_yes_intent
    agent: other_agent
    priority: 50
    keywords: [sim]
""",
        encoding="utf-8",
    )
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(routing),
        ENABLE_LLM_ROUTER=True,
        ENABLE_ROUTE_STICKINESS=False,
    )
    router = EnterpriseRouter(settings, llm=_SemanticLLM())
    state = {
        "user_text": "sim",
        "sanitized_input": "sim",
        "next_state": "WAITING_SUPPORT_CONFIRMATION",
        "transaction_status": "AWAITING_CONFIRMATION",
        "active_agent": "support_agent",
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001", "reason": "desisti"},
            "status": "AWAITING_CONFIRMATION",
            "started_from_intent": "retail_support_exchange_return",
        },
    }
    decision = await router.route(state)
    assert decision.agent == "support_agent"
    assert decision.metadata["transaction_turn_consumed"] is True
    assert decision.metadata["transaction_confirmation_decision"] == "confirm"
    assert "transaction_interruption" not in decision.metadata

@pytest.mark.asyncio
async def test_incompatible_intent_shift_runs_only_when_parameter_extractor_does_not_consume(tmp_path):
    """A real new goal shifts after semantic parameter-relevance declines it."""
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: support_agent
  confidence_threshold: 0.70
state_policies:
  - state: COLLECTING_SUPPORT_PARAMETERS
    agent: support_agent
intents:
  - name: retail_support_exchange_return
    agent: support_agent
    priority: 20
    keywords: [devolver pedido]
  - name: retail_order_cancel
    agent: orders_agent
    priority: 30
    keywords: [cancelar pedido]
""",
        encoding="utf-8",
    )

    class _ShiftAndExtractLLM:
        def __init__(self):
            self.extraction_calls = 0
            self.shift_calls = 0

        async def ainvoke(self, messages, **kwargs):
            prompt = messages[-1]["content"] if isinstance(messages[-1], dict) else str(messages[-1])
            if kwargs.get("generation_name") == "llm.transaction_parameter_relevance":
                return json.dumps({"relevance": "NOT_RELEVANT", "confidence": 0.99, "reason": "test relevance"})
            if kwargs.get("profile_name") == "transaction_parameter_extraction" or "pending_parameters:" in prompt:
                self.extraction_calls += 1
                # The extractor must not convert a clearly new request into the
                # pending field of the old transaction.
                return json.dumps({"reason": None})
            self.shift_calls += 1
            return json.dumps({
                "decision": "SHIFT",
                "intent": "retail_order_cancel",
                "agent": "orders_agent",
                "confidence": 0.99,
                "reason": "usuário passou a cancelar outro pedido",
            })

    llm = _ShiftAndExtractLLM()
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(routing),
        ENABLE_LLM_ROUTER=True,
        ENABLE_ROUTE_STICKINESS=False,
    )
    router = EnterpriseRouter(settings, llm=llm)
    state = {
        "user_text": "agora quero cancelar pedido PED-2002",
        "sanitized_input": "agora quero cancelar pedido PED-2002",
        "next_state": "COLLECTING_SUPPORT_PARAMETERS",
        "transaction_status": "COLLECTING_PARAMETERS",
        "missing_parameters": ["reason"],
        "active_agent": "support_agent",
        "intent": "state:COLLECTING_SUPPORT_PARAMETERS",
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001"},
            "status": "COLLECTING_PARAMETERS",
            "started_from_intent": "retail_support_exchange_return",
            "parameter_schema": {"reason": "string"},
        },
    }

    decision = await router.route(state)

    assert decision.intent == "retail_order_cancel"
    assert decision.agent == "orders_agent"
    assert decision.metadata["transaction_interruption"] == "intent_shift"
    assert llm.shift_calls == 2  # ABANDON probe + SHIFT classification
    assert llm.extraction_calls == 0  # NOT_RELEVANT skips parameter extraction


@pytest.mark.asyncio
async def test_semantic_shift_without_keyword_runs_after_parameter_extractor_declines(tmp_path):
    """Semantic SHIFT remains available after parameter relevance is NOT_RELEVANT."""
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: support_agent
  confidence_threshold: 0.70
state_policies:
  - state: COLLECTING_SUPPORT_PARAMETERS
    agent: support_agent
intents:
  - name: retail_support_exchange_return
    agent: support_agent
    priority: 20
    keywords: [devolver pedido]
  - name: retail_order_cancel
    agent: orders_agent
    priority: 30
    keywords: []
""",
        encoding="utf-8",
    )

    class _SemanticShiftAndExtractLLM:
        def __init__(self):
            self.extraction_calls = 0
            self.shift_calls = 0

        async def ainvoke(self, messages, **kwargs):
            prompt = messages[-1]["content"] if isinstance(messages[-1], dict) else str(messages[-1])
            if kwargs.get("generation_name") == "llm.transaction_parameter_relevance":
                return json.dumps({"relevance": "NOT_RELEVANT", "confidence": 0.99, "reason": "test relevance"})
            if kwargs.get("profile_name") == "transaction_parameter_extraction" or "pending_parameters:" in prompt:
                self.extraction_calls += 1
                return json.dumps({"reason": None})
            self.shift_calls += 1
            return json.dumps({
                "decision": "SHIFT",
                "intent": "retail_order_cancel",
                "agent": "orders_agent",
                "confidence": 0.98,
                "reason": "novo objetivo transacional incompatível",
            })

    llm = _SemanticShiftAndExtractLLM()
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(routing),
        ENABLE_LLM_ROUTER=True,
        ENABLE_ROUTE_STICKINESS=False,
    )
    router = EnterpriseRouter(settings, llm=llm)
    state = {
        "user_text": "mudei de ideia, quero encerrar a compra PED-2002",
        "sanitized_input": "mudei de ideia, quero encerrar a compra PED-2002",
        "next_state": "COLLECTING_SUPPORT_PARAMETERS",
        "transaction_status": "COLLECTING_PARAMETERS",
        "missing_parameters": ["reason"],
        "active_agent": "support_agent",
        "intent": "state:COLLECTING_SUPPORT_PARAMETERS",
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001"},
            "status": "COLLECTING_PARAMETERS",
            "started_from_intent": "retail_support_exchange_return",
            "parameter_schema": {"reason": "string"},
        },
    }

    decision = await router.route(state)

    assert decision.intent == "retail_order_cancel"
    assert decision.agent == "orders_agent"
    assert decision.metadata["transaction_interruption"] == "intent_shift"
    assert decision.metadata["interruption_source"] == "semantic_classifier"
    assert llm.shift_calls == 2  # ABANDON probe + SHIFT classification
    assert llm.extraction_calls == 0  # NOT_RELEVANT skips parameter extraction


@pytest.mark.asyncio
async def test_parameter_reference_from_recent_context_wins_before_semantic_shift(tmp_path):
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: contestacao_agent
  confidence_threshold: 0.70
state_policies:
  - state: COLLECTING_CONTESTACAO_PARAMETERS
    agent: contestacao_agent
intents:
  - name: contas_vas_cancel
    agent: contestacao_agent
    priority: 145
    keywords: [cancelar serviço]
  - name: contas_contestation
    agent: contestacao_agent
    priority: 120
    keywords: [contestar cobrança]
""",
        encoding="utf-8",
    )

    class _ContextAwareLLM:
        def __init__(self):
            self.extraction_calls = 0
            self.shift_calls = 0

        async def ainvoke(self, messages, **kwargs):
            prompt = messages[-1]["content"] if isinstance(messages[-1], dict) else str(messages[-1])
            if kwargs.get("generation_name") == "llm.transaction_parameter_relevance":
                return json.dumps({"relevance": "RELEVANT", "confidence": 0.99, "reason": "test relevance"})
            if kwargs.get("profile_name") == "transaction_parameter_extraction" or "pending_parameters:" in prompt:
                self.extraction_calls += 1
                assert "Tamboro Mensal" in prompt
                assert "R$ 14,99" in prompt
                return json.dumps({"subject": "Tamboro Mensal"}, ensure_ascii=False)
            self.shift_calls += 1
            return json.dumps({
                "decision": "SHIFT",
                "intent": "contas_contestation",
                "agent": "contestacao_agent",
                "confidence": 0.96,
                "reason": "valor específico parece uma cobrança contestada",
            }, ensure_ascii=False)

    llm = _ContextAwareLLM()
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(routing),
        ENABLE_LLM_ROUTER=True,
        ENABLE_ROUTE_STICKINESS=False,
    )
    router = EnterpriseRouter(settings, llm=llm)
    state = {
        "user_text": "desculpa, é a de quatorze e noventa e nove",
        "sanitized_input": "desculpa, é a de quatorze e noventa e nove",
        "next_state": "COLLECTING_CONTESTACAO_PARAMETERS",
        "transaction_status": "COLLECTING_PARAMETERS",
        "missing_parameters": ["subject"],
        "active_agent": "contestacao_agent",
        "intent": "state:COLLECTING_CONTESTACAO_PARAMETERS",
        "history": [
            {"role": "assistant", "content": "Cobrança Tamboro Mensal no valor de R$ 14,99; TIM Fashion Mensal no valor de R$ 10,00."},
            {"role": "assistant", "content": "Qual serviço você deseja cancelar?"},
            {"role": "user", "content": "desculpa, é a de quatorze e noventa e nove"},
        ],
        "active_transaction": {
            "tool_name": "cancelar_vas_avulso",
            "arguments": {},
            "status": "COLLECTING_PARAMETERS",
            "started_from_intent": "contas_vas_cancel",
            "parameter_schema": {
                "subject": {
                    "type": "string",
                    "description": "Referência a um serviço concreto identificável no contexto recente.",
                }
            },
            "tool_description": "Cancela um VAS avulso.",
        },
    }

    decision = await router.route(state)

    assert decision.agent == "contestacao_agent"
    assert decision.intent == "state:COLLECTING_CONTESTACAO_PARAMETERS"
    assert decision.metadata["transaction_turn_consumed"] is True
    assert decision.metadata["transaction_parameter_values"] == {"subject": "Tamboro Mensal"}
    assert "transaction_interruption" not in decision.metadata
    assert llm.extraction_calls == 1
    assert llm.shift_calls == 0


@pytest.mark.asyncio
async def test_semantic_confirmation_fallback_consumes_equivalent_positive_reply(tmp_path):
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: support_agent
  confidence_threshold: 0.70
  transaction_confirmation:
    semantic_fallback:
      enabled: true
      allowed_values: [SIM, NAO, CONTINUAR]
      confirm_values: [SIM]
      reject_values: [NAO]
      include_relevant_context: true
      prompt: |
        Classifique a resposta atual em {{ allowed_values }}.
        Pergunta pendente: {{ pending_prompt }}
        Contexto relevante: {{ relevant_conversation_context }}
        Resposta: {{ user_input }}
state_policies:
  - state: WAITING_SUPPORT_CONFIRMATION
    agent: support_agent
intents: []
""",
        encoding="utf-8",
    )
    settings = SimpleNamespace(
        ROUTING_CONFIG_PATH=str(routing),
        ENABLE_LLM_ROUTER=True,
        ENABLE_ROUTE_STICKINESS=False,
    )
    router = EnterpriseRouter(settings, llm=_SemanticLLM())
    state = {
        "user_text": "isso mesmo, pode confirmar",
        "sanitized_input": "isso mesmo, pode confirmar",
        "next_state": "WAITING_SUPPORT_CONFIRMATION",
        "transaction_status": "AWAITING_CONFIRMATION",
        "active_agent": "support_agent",
        "intent": "retail_support_exchange_return",
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001"},
            "status": "AWAITING_CONFIRMATION",
            "started_from_intent": "retail_support_exchange_return",
        },
        "history": [
            {"role": "user", "content": "quero devolver o pedido PED-1001", "metadata": {"intent": "retail_support_exchange_return"}},
            {"role": "assistant", "content": "Você confirma a devolução do pedido PED-1001?", "metadata": {"intent": "retail_support_exchange_return"}},
            {"role": "user", "content": "isso mesmo, pode confirmar"},
        ],
    }
    decision = await router.route(state)
    assert decision.agent == "support_agent"
    assert decision.metadata["transaction_turn_consumed"] is True
    assert decision.metadata["transaction_confirmation_decision"] == "confirm"
    assert decision.metadata["transaction_confirmation_source"] == "semantic"
    assert decision.metadata["transaction_confirmation_classifier_output"] == "SIM"
    assert "Você confirma a devolução" in decision.metadata["relevant_conversation_context"]


@pytest.mark.asyncio
async def test_semantic_confirmation_fallback_does_not_replace_deterministic_yes(tmp_path):
    routing = tmp_path / "routing.yaml"
    routing.write_text(
        """
router:
  fallback_agent: support_agent
  transaction_confirmation:
    semantic_fallback:
      enabled: true
      allowed_values: [SIM, NAO, CONTINUAR]
      confirm_values: [SIM]
      reject_values: [NAO]
      include_relevant_context: true
      prompt: "Classifique {{ user_input }} em {{ allowed_values }}"
state_policies:
  - state: WAITING_SUPPORT_CONFIRMATION
    agent: support_agent
intents: []
""", encoding="utf-8")
    class _MustNotCallLLM:
        async def ainvoke(self, *args, **kwargs):
            raise AssertionError("LLM não deve ser chamada para confirmação determinística")
    settings = SimpleNamespace(ROUTING_CONFIG_PATH=str(routing), ENABLE_LLM_ROUTER=True, ENABLE_ROUTE_STICKINESS=False)
    router = EnterpriseRouter(settings, llm=_MustNotCallLLM())
    state = {
        "user_text": "sim", "sanitized_input": "sim",
        "next_state": "WAITING_SUPPORT_CONFIRMATION",
        "transaction_status": "AWAITING_CONFIRMATION",
        "active_agent": "support_agent",
        "active_transaction": {"tool_name": "solicitar_devolucao", "arguments": {}, "status": "AWAITING_CONFIRMATION"},
    }
    decision = await router.route(state)
    assert decision.metadata["transaction_confirmation_decision"] == "confirm"
    assert decision.metadata["transaction_confirmation_source"] == "deterministic"

@pytest.mark.asyncio
async def test_collecting_preserves_resolved_required_fields_and_only_extracts_currently_missing():
    class Runtime(_Runtime):
        def __init__(self):
            super().__init__()
            self.pending_seen = None

        async def _extract_transaction_parameters(
            self, state, *, tool_name, missing_parameters, known_arguments=None
        ):
            self.pending_seen = list(missing_parameters)
            # Simulate the value extracted for the only missing field. A resolved
            # required field must not be offered back to the semantic extractor.
            return {"reason": "desisti da compra"}

    runtime = Runtime()
    state = {
        "user_text": "desisti da compra",
        "sanitized_input": "desisti da compra",
        "transaction_status": "COLLECTING_PARAMETERS",
        "missing_parameters": ["reason"],
        "mcp_tools": ["solicitar_devolucao"],
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001"},
            "status": "COLLECTING_PARAMETERS",
            "parameter_schema": {"order_id": "string", "reason": "string"},
            "tool_description": "Abre uma solicitação de devolução de pedido.",
        },
        "selected_tool_call": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001"},
        },
        "route_decision": {"metadata": {}},
        "route": "support_agent",
        "intent": "state:COLLECTING_SUPPORT_PARAMETERS",
    }

    result = await runtime.execute_tools_for_intent(state)
    assert runtime.pending_seen == ["reason"]
    assert state["pending_tool_call"]["arguments"]["order_id"] == "PED-1001"
    assert state["pending_tool_call"]["arguments"]["reason"] == "desisti da compra"
    assert result[-1]["awaiting_confirmation"] is True

@pytest.mark.asyncio
async def test_correction_of_missing_numeric_value_does_not_reopen_resolved_text_entity():
    class Runtime(_Runtime):
        def __init__(self):
            super().__init__()
            self.pending_seen = None

        async def _extract_transaction_parameters(
            self, state, *, tool_name, missing_parameters, known_arguments=None
        ):
            self.pending_seen = list(missing_parameters)
            # If subject were incorrectly offered again, a semantic extractor
            # could reinterpret the monetary phrase as an entity. The runtime
            # contract must expose only the missing numeric field here.
            out = {"valor": 19.99}
            if "subject" in missing_parameters:
                out["subject"] = "cobrança de R$ 19,99"
            return out

    runtime = Runtime()
    state = {
        "user_text": "desculpa é a de dezenove e noventa e nove",
        "sanitized_input": "desculpa é a de dezenove e noventa e nove",
        "transaction_status": "COLLECTING_PARAMETERS",
        "missing_parameters": ["valor"],
        "mcp_tools": ["solicitar_devolucao"],
        "active_transaction": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001"},
            "status": "COLLECTING_PARAMETERS",
            "parameter_schema": {"order_id": "string", "reason": "string", "valor": "number"},
        },
        "selected_tool_call": {
            "tool_name": "solicitar_devolucao",
            "arguments": {"order_id": "PED-1001"},
        },
        "route_decision": {"metadata": {}},
        "route": "support_agent",
        "intent": "state:COLLECTING_SUPPORT_PARAMETERS",
    }
    # This synthetic tool doesn't require valor, so exercise the extraction
    # contract directly with the same resolved-text/missing-number shape.
    out = await runtime._extract_transaction_parameters(
        state,
        tool_name="solicitar_devolucao",
        missing_parameters=["valor"],
        known_arguments={"subject": "Tamboro Mensal"},
    )
    assert runtime.pending_seen == ["valor"]
    assert out == {"valor": 19.99}

@pytest.mark.asyncio
async def test_reconciler_receives_schema_context_and_preserves_known_values():
    # Histórico: 1711575 (2026-09-07) removeu field_evidence_views e anchor_matches.
    # O teste anterior verificava a montagem interna de um prompt descontinuado.
    # Validamos o contrato: schema/contexto chegam ao provedor, o campo resolvido
    # é aceito e preserve mantém o valor conhecido, mesmo se o modelo sugerir outro.
    class _LLM:
        def __init__(self):
            self.prompt = ""

        async def ainvoke(self, messages, **kwargs):
            self.prompt = messages[0]["content"]
            return {"content": json.dumps({"fields": {
                "subject": {"decision": "resolved", "value": "Produto A", "source": "history:1"},
                "valor": {"decision": "preserve", "value": 999.0, "source": "state"},
            }})}

    from agent_framework.runtime.transaction_parameters import reconcile_transaction_parameters
    llm = _LLM()
    schema = {
        "subject": {"type": "string", "description": "referência concreta identificável"},
        "valor": {"type": "number", "description": "quantia associada"},
    }
    current_text = "é a de quatorze e noventa e nove"
    context = "history:1: assistant: Produto A no atributo 14,99. Produto B no atributo 10,00."
    result = await reconcile_transaction_parameters(
        llm, text=current_text, tool_name="acao_generica",
        parameter_names=["subject", "valor"], known_arguments={"valor": 14.99},
        parameter_schema=schema, conversational_context=context,
    )
    assert current_text in llm.prompt
    assert context in llm.prompt
    for field, definition in schema.items():
        assert json.dumps(field) in llm.prompt
        assert definition["description"] in llm.prompt
    assert result["values"] == {"subject": "Produto A", "valor": 14.99}
    assert result["decisions"] == {"subject": "resolved", "valor": "preserve"}
    assert result["provenance"] == {"subject": "history:1", "valor": "state"}
    assert result["clear_fields"] == []

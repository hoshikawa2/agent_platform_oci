"""Optional cognitive topology planning for the enterprise router.

This module deliberately does not replace EnterpriseRouter, StateGraph or the
transaction runtime.  ``CognitiveRouter`` only plans a bounded execution shape
after the ordinary enterprise decision has selected the agent and intent.
Applications opt in by constructing ``CognitiveEnterpriseRouter`` in code;
legacy applications continue to instantiate ``EnterpriseRouter`` unchanged.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from agent_framework.decisions import choice, invoke as decision_invoke

from .enterprise_router import EnterpriseRouter
from .models import RouteDecision


@dataclass(frozen=True)
class CognitiveProtocol:
    """A registered, allowlisted execution shape.

    The router can select only protocols supplied by the application.  A
    protocol is a planning contract; graph/workflow builders remain owned by
    the application and are never invented by the model.
    """

    protocol_id: str
    topology: str
    description: str
    risk: str = "low"
    transactional: bool = False


@dataclass(frozen=True)
class CognitivePlan:
    protocol_id: str
    topology: str
    confidence: float
    risk: str
    approval_required: bool
    capabilities: tuple[str, ...]
    delegate_agents: tuple[str, ...]
    reason: str
    method: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol_id,
            "topology": self.topology,
            "confidence": self.confidence,
            "risk": self.risk,
            "approval_required": self.approval_required,
            "capabilities": list(self.capabilities),
            "delegate_agents": list(self.delegate_agents),
            "reason": self.reason,
            "method": self.method,
        }


@dataclass(frozen=True)
class CognitiveCompiledExecution:
    """Safe execution binding produced by the optional dynamic mode.

    The compiler binds a cognitive protocol to an executor already owned by
    the application. It never creates arbitrary agents, tools or permissions.
    """

    protocol_id: str
    entrypoint: str
    route: str | None
    max_parallel: int = 1
    max_iterations: int = 1
    transactional: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol_id,
            "entrypoint": self.entrypoint,
            "route": self.route,
            "max_parallel": self.max_parallel,
            "max_iterations": self.max_iterations,
            "transactional": self.transactional,
        }


class CognitiveCompiler:
    """Compile a plan into a registered execution path.

    This is deliberately bounded automation. The default builders point to
    existing AgentWorkflow entrypoints. Applications may provide their own
    mapping, but every protocol must be registered before it can execute.
    """

    DEFAULT_BUILDERS = {
        "direct_response": ("agent", 1, 1),
        "specialist_fanout": ("supervisor_agent", 4, 1),
        "debate": ("supervisor_agent", 4, 2),
        "loop_validation": ("supervisor_agent", 1, 3),
        "transactional_workflow": ("workflow", 1, 1),
        "approval_gated_execution": ("workflow", 1, 1),
    }

    def __init__(self, builders: Mapping[str, tuple[str, int, int]] | None = None):
        self.builders = dict(builders or self.DEFAULT_BUILDERS)

    def compile(self, plan: CognitivePlan, decision: RouteDecision) -> CognitiveCompiledExecution:
        builder = self.builders.get(plan.protocol_id)
        if builder is None:
            raise ValueError(f"Protocolo sem executor registrado: {plan.protocol_id}")
        entrypoint, max_parallel, max_iterations = builder
        route = decision.agent or decision.route
        if entrypoint == "supervisor_agent":
            route = "supervisor_agent"
        return CognitiveCompiledExecution(
            protocol_id=plan.protocol_id,
            entrypoint=entrypoint,
            route=route,
            max_parallel=max(1, int(max_parallel)),
            max_iterations=max(1, int(max_iterations)),
            transactional=plan.protocol_id in {"transactional_workflow", "approval_gated_execution"},
        )


DEFAULT_PROTOCOLS: tuple[CognitiveProtocol, ...] = (
    CognitiveProtocol(
        "direct_response", "single_agent", "Uma resposta de um único especialista."
    ),
    CognitiveProtocol(
        "specialist_fanout",
        "supervisor_fanout",
        "Especialistas trabalham sobre partes independentes e o supervisor consolida.",
    ),
    CognitiveProtocol(
        "debate",
        "debate_and_judge",
        "Especialistas apresentam alternativas e um revisor consolida a decisão.",
    ),
    CognitiveProtocol(
        "loop_validation",
        "iterative_review",
        "Um resultado é revisado até atingir os critérios ou o limite de tentativas.",
    ),
    CognitiveProtocol(
        "transactional_workflow",
        "deterministic_transaction",
        "Workflow determinístico com parâmetros, confirmação, MCP e Saga.",
        risk="high",
        transactional=True,
    ),
    CognitiveProtocol(
        "approval_gated_execution",
        "approval_interrupt",
        "A operação fica retida até consentimento explícito.",
        risk="high",
        transactional=True,
    ),
)


class CognitiveRouter:
    """Optional planner that enriches an existing enterprise route.

    ``CognitiveRouter`` never changes the selected agent or intent.  It adds a
    validated ``metadata['cognitive']`` plan to the existing ``RouteDecision``.
    This keeps route stickiness, intent shift, multi-intent precedence,
    parameter extraction and transactional interruption in EnterpriseRouter.

    ``semantic=True`` permits an LLM to choose among the application's
    allowlisted protocols when deterministic rules do not settle the shape.
    The deterministic policy remains the fail-safe when the model is absent,
    invalid, or unavailable.
    """

    def __init__(
        self,
        *,
        protocols: Sequence[CognitiveProtocol] | None = None,
        llm: Any | None = None,
        telemetry: Any | None = None,
        semantic: bool = False,
        approval_threshold: str = "high",
        execution_mode: str = "bounded",
        compiler: CognitiveCompiler | None = None,
    ) -> None:
        registered = tuple(protocols or DEFAULT_PROTOCOLS)
        if not registered:
            raise ValueError("CognitiveRouter requer pelo menos um protocolo")
        self.protocols = {item.protocol_id: item for item in registered}
        self.llm = llm
        self.telemetry = telemetry
        self.semantic = bool(semantic)
        self.approval_threshold = str(approval_threshold or "high").lower()
        self.execution_mode = str(execution_mode or "bounded").lower()
        if self.execution_mode not in {"bounded", "dynamic"}:
            raise ValueError("execution_mode deve ser 'bounded' ou 'dynamic'")
        self.compiler = compiler or CognitiveCompiler()

    async def plan(self, state: Mapping[str, Any], decision: RouteDecision) -> RouteDecision:
        """Return the legacy decision enriched with an optional cognitive plan."""
        plan = await self._choose(state, decision)
        metadata = dict(decision.metadata or {})
        metadata["cognitive"] = plan.as_dict()
        if self.execution_mode == "dynamic":
            try:
                compiled = self.compiler.compile(plan, decision)
                metadata["cognitive"]["execution_mode"] = "dynamic"
                metadata["cognitive"]["compiled_execution"] = compiled.as_dict()
            except ValueError as exc:
                metadata["cognitive"]["execution_mode"] = "bounded_fallback"
                metadata["cognitive"]["compiler_error"] = str(exc)
        else:
            metadata["cognitive"]["execution_mode"] = "bounded"
        enriched = decision.model_copy(update={"metadata": metadata})
        if self.telemetry is not None:
            await self.telemetry.event(
                "router.cognitive.plan",
                {
                    "session_id": state.get("session_id"),
                    "agent": decision.agent,
                    "intent": decision.intent,
                    **plan.as_dict(),
                },
            )
        return enriched

    async def _choose(self, state: Mapping[str, Any], decision: RouteDecision) -> CognitivePlan:
        deterministic = self._deterministic(state, decision)
        if self.semantic and self.llm is not None and deterministic.method == "heuristic":
            semantic = await self._semantic(state, decision)
            if semantic is not None:
                return semantic
        return deterministic

    def _protocol(self, protocol_id: str) -> CognitiveProtocol:
        selected = self.protocols.get(protocol_id)
        if selected is not None:
            return selected
        fallback = self.protocols.get("direct_response") or next(iter(self.protocols.values()))
        return fallback

    @staticmethod
    def _text(state: Mapping[str, Any]) -> str:
        return str(state.get("sanitized_input") or state.get("user_text") or "").strip()

    @staticmethod
    def _operations(decision: RouteDecision) -> list[dict[str, Any]]:
        plan = (decision.metadata or {}).get("multi_intent_plan")
        operations = plan.get("operations") if isinstance(plan, dict) else []
        return [item for item in operations if isinstance(item, dict)]

    def _deterministic(self, state: Mapping[str, Any], decision: RouteDecision) -> CognitivePlan:
        text = self._text(state).casefold()
        operations = self._operations(decision)
        active_tx = state.get("active_transaction")
        transaction_status = str(state.get("transaction_status") or "").upper()
        # A tool is not automatically a transaction: read-only MCP operations
        # such as consultar_fatura must remain direct responses. Treat the
        # turn as transactional only when a transaction is already pending or
        # the intent/tool name contains an explicit write operation.
        write_tokens = (
            "cancel", "devolver", "trocar", "alterar", "pagar", "contratar",
            "ativar", "bloquear", "desbloquear", "atualizar", "concluir",
            "refund", "cancelar", "return", "change", "purchase", "approve",
        )
        operation_text = " ".join((decision.intent or "", *decision.mcp_tools)).casefold()
        write_intent = any(token in operation_text for token in write_tokens)
        transactional = bool(
            isinstance(active_tx, dict) and active_tx.get("tool_name")
        ) or transaction_status in {"COLLECTING_PARAMETERS", "AWAITING_CONFIRMATION"} \
            or bool((decision.metadata or {}).get("confirmation_required")) \
            or write_intent
        capabilities = tuple(
            str(item) for item in (decision.mcp_tools or []) if str(item).strip()
        )
        delegate_agents = tuple(
            dict.fromkeys(
                str(item.get("agent") or "").strip()
                for item in operations
                if str(item.get("agent") or "").strip()
            )
        )

        if transactional or capabilities:
            protocol_id = (
                "approval_gated_execution"
                if bool((decision.metadata or {}).get("confirmation_required"))
                else "transactional_workflow"
            )
            reason = "A rota enterprise selecionou uma intenção com efeito ou contexto transacional."
            risk = "high"
        elif len(delegate_agents) > 1 or len(operations) > 1:
            protocol_id = "specialist_fanout"
            reason = "O plano multi-intent contém mais de um especialista autorizado."
            risk = "medium"
        elif re.search(r"\b(debate|critique|prós|contras|alternativas|compare)\b", text):
            protocol_id = "debate"
            reason = "A linguagem pede comparação crítica ou alternativas."
            risk = "medium"
        elif re.search(r"\b(revise|revisar|validar|valide|até passar|iterar)\b", text):
            protocol_id = "loop_validation"
            reason = "A solicitação pede revisão ou validação iterativa."
            risk = "medium"
        else:
            protocol_id = "direct_response"
            reason = "Não há evidência suficiente para uma topologia mais complexa."
            risk = "low"

        protocol = self._protocol(protocol_id)
        approval = risk == self.approval_threshold or protocol.risk == "high"
        return CognitivePlan(
            protocol_id=protocol.protocol_id,
            topology=protocol.topology,
            confidence=0.92 if protocol.protocol_id != "direct_response" else 0.78,
            risk=risk,
            approval_required=approval,
            capabilities=capabilities,
            delegate_agents=delegate_agents,
            reason=reason,
            method="heuristic",
        )

    async def _semantic(
        self, state: Mapping[str, Any], decision: RouteDecision
    ) -> CognitivePlan | None:
        """Ask the model only for an allowlisted protocol, never for an agent/tool."""
        allowed = list(self.protocols.values())
        prompt = {
            "message": self._text(state),
            "agent": decision.agent,
            "intent": decision.intent,
            "available_protocols": [
                {"id": item.protocol_id, "description": item.description}
                for item in allowed
            ],
            "instruction": "Return only protocol, confidence and reason. Do not choose agents, tools or authorization.",
        }
        try:
            answer = await decision_invoke(
                self.llm,
                [
                    {
                        "role": "system",
                        "content": "Você é um planejador de topologia. Escolha somente um protocolo permitido.",
                    },
                    {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
                ],
                temperature=0.0,
                fallback_max_tokens=256,
                decision_point="cognitive_router",
                decision_questions=[choice("protocol", [item.protocol_id for item in allowed])],
                profile_name="cognitive_router",
                component_name="cognitive_router",
                generation_name="llm.cognitive_router",
            )
            data = json.loads(str(answer))
            protocol = self.protocols.get(str(data.get("protocol") or "").strip())
            confidence = float(data.get("confidence") or 0.0)
            if protocol is None or confidence < 0.65:
                return None
            risk = "high" if protocol.risk == "high" else "medium"
            return CognitivePlan(
                protocol_id=protocol.protocol_id,
                topology=protocol.topology,
                confidence=confidence,
                risk=risk,
                approval_required=protocol.risk == "high",
                capabilities=tuple(str(item) for item in decision.mcp_tools),
                delegate_agents=tuple(),
                reason=str(data.get("reason") or "Protocolo selecionado pelo planejador semântico."),
                method="llm",
            )
        except Exception:
            return None


class CognitiveEnterpriseRouter(EnterpriseRouter):
    """EnterpriseRouter with optional cognitive topology planning.

    Existing ``EnterpriseRouter`` users are untouched.  This subclass is an
    explicit code-level opt-in and delegates all state/transaction precedence
    to the base router before asking ``CognitiveRouter`` for a topology plan.
    """

    def __init__(self, settings, llm=None, telemetry=None, *, cognitive_router: CognitiveRouter | None = None):
        super().__init__(settings, llm=llm, telemetry=telemetry)
        self.cognitive_router = cognitive_router or CognitiveRouter(llm=llm, telemetry=telemetry)

    async def route(self, state: dict[str, Any]) -> RouteDecision:
        decision = await super().route(state)
        metadata = decision.metadata or {}
        if metadata.get("route_bypassed") or metadata.get("workflow_resume"):
            return decision
        return await self.cognitive_router.plan(state, decision)


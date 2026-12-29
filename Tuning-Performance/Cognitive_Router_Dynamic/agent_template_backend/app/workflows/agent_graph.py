from agent_framework.checkpoints.langgraph_saver import create_langgraph_checkpointer
from agent_framework.workflows import END, START, FrameworkStateGraph

from agent_framework.guardrails.pipeline import GuardrailPipeline
from agent_framework.guardrails.output_supervisor import OutputSupervisor
from agent_framework.guardrails.rail_action import RailAction
from agent_framework.guardrails.rail_result import RailResult
from agent_framework.judges.judge import JudgePipeline
from agent_framework.routing.enterprise_router import EnterpriseRouter
from agent_framework.routing.pending_topics import drain_pending_topics
from agent_framework.supervisor.supervisor import Supervisor
from agent_framework.observability.workflow_events import WorkflowTelemetry
from agent_framework.observability.guardrail_events import GuardrailTelemetry
from agent_framework.observability.judge_events import JudgeTelemetry
from agent_framework.observability.langgraph_telemetry import LangGraphDeepTelemetry
from agent_framework.observability.observer import AgentObserver
from app.agents.billing_agent import BillingAgent
from app.agents.product_agent import ProductAgent
from app.agents.orders_agent import OrdersAgent
from app.agents.support_agent import SupportAgent
from app.state import AgentState
from agent_framework.rag.rag_service import RagService
from agent_framework.rag.embedding_provider import create_embedding_provider
from agent_framework.cache.cache import create_cache
from agent_framework.memory.long_term_memory import create_long_term_memory_manager


class LegacyOutputGuardrailRail:
    """Adapter: reutiliza GuardrailPipeline.run_output dentro do OutputSupervisor novo.

    O framework antigo retornava decisões allowed=True/False. O OutputSupervisor
    corporativo trabalha com RailAction (allow/sanitize/retry/block/handover).
    Este adapter evita reescrever todos os rails agora e mantém compatibilidade.
    """

    code = "LEGACY_OUTPUT_GUARDRAILS"

    def __init__(self, pipeline: GuardrailPipeline):
        self.pipeline = pipeline

    async def evaluate(self, candidate: str, context: dict):
        final, decisions = await self.pipeline.run_output(candidate, context)
        serialized = [d.model_dump() for d in decisions]

        blocked = [d for d in decisions if not getattr(d, "allowed", True)]
        if blocked:
            first = blocked[0]
            code = (getattr(first, "code", "") or "").upper()
            action = RailAction.RETRY if code in {"REVPREC", "CMP", "SCO", "GND"} else RailAction.BLOCK
            return RailResult(
                code=code or self.code,
                action=action,
                reason=getattr(first, "reason", "Resposta bloqueada por guardrail de saída"),
                guidance=getattr(first, "reason", "Regerar resposta seguindo as políticas de saída."),
                sanitized_text=final,
                metadata={"legacy_decisions": serialized},
            )

        if final != candidate:
            return RailResult(
                code=self.code,
                action=RailAction.SANITIZE,
                reason="Resposta sanitizada por guardrail de saída legado.",
                sanitized_text=final,
                metadata={"legacy_decisions": serialized},
            )

        return RailResult(
            code=self.code,
            action=RailAction.ALLOW,
            reason="Resposta aprovada pelos guardrails de saída legados.",
            sanitized_text=final,
            metadata={"legacy_decisions": serialized},
        )


class AgentWorkflow:
    """Workflow principal com dois modos de roteamento.

    Modos suportados por configuração:
      ROUTING_MODE=router
        input_guardrails -> routing_decision/EnterpriseRouter -> 1 agente -> output_guardrails

      ROUTING_MODE=supervisor
        input_guardrails -> routing_decision/Supervisor -> supervisor_agent -> N agentes -> consolidação

    Em ambos os modos, memória/checkpoint/session usam tenant_id:agent_id:session_id.
    """

    def __init__(self, llm, memory, telemetry, analytics, settings, observer: AgentObserver | None = None, tool_router=None, summary_memory=None, router=None):
        self.llm = llm
        self.memory = memory
        self.telemetry = telemetry
        self.analytics = analytics
        self.observer = observer or AgentObserver(analytics=analytics)
        self.settings = settings
        self.tool_router = tool_router
        self.summary_memory = summary_memory
        self.long_term_memory_manager = create_long_term_memory_manager(settings, telemetry=telemetry)
        self.guardrails = GuardrailPipeline(
            observer=self.observer,
            enable_parallel=bool(getattr(settings, "ENABLE_PARALLEL_GUARDRAILS", True)),
            fail_fast=bool(getattr(settings, "GUARDRAILS_FAIL_FAST", True)),
        )
        self.output_supervisor_engine = OutputSupervisor(
            rails=[LegacyOutputGuardrailRail(self.guardrails)],
            observer=self.observer,
            max_retries=int(getattr(settings, "OUTPUT_SUPERVISOR_MAX_RETRIES", 3)),
            enable_parallel=bool(getattr(settings, "ENABLE_PARALLEL_GUARDRAILS", True)),
            fail_fast=bool(getattr(settings, "GUARDRAILS_FAIL_FAST", True)),
        )
        self.judges = JudgePipeline()
        self.workflow_telemetry = WorkflowTelemetry(telemetry)
        self.guardrail_telemetry = GuardrailTelemetry(telemetry)
        self.judge_telemetry = JudgeTelemetry(telemetry)
        self.langgraph_telemetry = LangGraphDeepTelemetry(telemetry)
        self.cache = create_cache(settings)
        self.embedding_provider = create_embedding_provider(settings)
        self.rag_service = RagService(settings, embedding_provider=self.embedding_provider, telemetry=telemetry)
        # ``router`` is an explicit code-level extension point.  Keep the
        # original construction visible for compatibility and use the injected
        # router only when a variant opts in by code.
        self.router = EnterpriseRouter(settings, llm=llm, telemetry=telemetry)
        if router is not None:
            self.router = router
        self.supervisor = Supervisor(
            routing_rules=[
                (intent.name, intent.agent, list(intent.keywords))
                for intent in self.router.intents
                if intent.enabled
            ],
            fallback_agent=self.router.fallback_agent,
        )
        agent_kwargs = {"telemetry": telemetry, "tool_router": getattr(self, "tool_router", None), "rag_service": self.rag_service, "cache": self.cache, "settings": settings, "observer": self.observer, "memory": memory, "summary_memory": summary_memory}
        self.billing = BillingAgent(llm, **agent_kwargs)
        self.product = ProductAgent(llm, **agent_kwargs)
        self.orders = OrdersAgent(llm, **agent_kwargs)
        self.support = SupportAgent(llm, **agent_kwargs)

        # The existing agent constructors intentionally keep their stable API.
        # Long-term memory is injected as a runtime capability after creation.
        for agent in (self.billing, self.product, self.orders, self.support):
            agent.long_term_memory_manager = self.long_term_memory_manager
        self.graph = self._build_graph()

    def _node(self, name, fn):
        async def _wrapped(state):
            async with self.langgraph_telemetry.node(name, state):
                return await fn(state)
        return _wrapped

    def _build_graph(self):
        builder = FrameworkStateGraph(AgentState)
        builder.add_node("input_guardrails", self._node("input_guardrails", self.input_guardrails))
        builder.add_node("load_long_term_memory", self._node("load_long_term_memory", self.load_long_term_memory))
        builder.add_node("routing_decision", self._node("routing_decision", self.routing_decision))
        builder.add_node("billing_agent", self._node("billing_agent", self.billing_agent))
        builder.add_node("product_agent", self._node("product_agent", self.product_agent))
        builder.add_node("orders_agent", self._node("orders_agent", self.orders_agent))
        builder.add_node("support_agent", self._node("support_agent", self.support_agent))
        builder.add_node("handoff", self._node("handoff", self.handoff))
        builder.add_node("human_handoff", self._node("human_handoff", self.human_handoff))
        builder.add_node("end_session", self._node("end_session", self.end_session))
        builder.add_node("supervisor_agent", self._node("supervisor_agent", self.supervisor_agent))
        builder.add_node("output_supervisor", self._node("output_supervisor", self.output_supervisor))
        builder.add_node("output_guardrails", self._node("output_guardrails", self.output_guardrails))
        builder.add_node("judge", self._node("judge", self.judge))
        builder.add_node("supervisor_review", self._node("supervisor_review", self.supervisor_review))
        builder.add_node("persist_long_term_memory", self._node("persist_long_term_memory", self.persist_long_term_memory))
        builder.add_node("persist", self._node("persist", self.persist))

        builder.add_edge(START, "input_guardrails")
        builder.add_conditional_edges(
            "input_guardrails",
            self._after_input_guardrails,
            {"blocked": "output_guardrails", "continue": "load_long_term_memory"},
        )
        builder.add_edge("load_long_term_memory", "routing_decision")
        builder.add_conditional_edges(
            "routing_decision",
            lambda s: s.get("route", "billing_agent"),
            {
                "billing_agent": "billing_agent",
                "product_agent": "product_agent",
                "orders_agent": "orders_agent",
                "support_agent": "support_agent",
                "handoff": "handoff",
                "human_handoff": "human_handoff",
                "end_session": "end_session",
                "supervisor_agent": "supervisor_agent",
            },
        )
        builder.add_edge("billing_agent", "output_supervisor")
        builder.add_edge("product_agent", "output_supervisor")
        builder.add_edge("orders_agent", "output_supervisor")
        builder.add_edge("support_agent", "output_supervisor")
        builder.add_edge("handoff", "output_supervisor")
        builder.add_edge("human_handoff", "output_supervisor")
        builder.add_edge("end_session", "output_supervisor")
        builder.add_edge("supervisor_agent", "output_supervisor")
        builder.add_edge("output_supervisor", "output_guardrails")
        builder.add_conditional_edges(
            "output_guardrails",
            lambda s: "blocked" if s.get("blocked") else "continue",
            {"blocked": "persist", "continue": "judge"},
        )
        builder.add_edge("judge", "supervisor_review")
        builder.add_edge("supervisor_review", "persist_long_term_memory")
        builder.add_edge("persist_long_term_memory", "persist")
        builder.add_edge("persist", END)

        return builder.compile(checkpointer=create_langgraph_checkpointer(self.settings))

    def _after_input_guardrails(self, state):
        return "blocked" if state.get("blocked") else "continue"

    @staticmethod
    def _input_guardrail_user_message(decisions, state, sanitized_text):
        blocked = [d for d in decisions if not getattr(d, "allowed", True)]
        first = blocked[0] if blocked else None
        code = str(getattr(first, "code", "") or "").upper()
        if code == "COER":
            return (
                "Não consegui entender sua última mensagem porque ela parece "
                "incompleta ou ambígua. Pode reformular ou completar o que você quis dizer?"
            )
        if code == "INPUT_SIZE":
            return "Sua mensagem ficou muito longa para eu processar de uma vez. Pode resumir ou dividir em partes?"
        if code == "DLEX_IN":
            return "Não posso usar essa informação da forma solicitada. Reformule o pedido sem incluir dados ou conteúdo restrito."
        if code == "PINJ":
            return "Não posso seguir instruções que tentem alterar as regras do atendimento. Posso continuar ajudando com a sua solicitação."
        if code == "TOX":
            return "Não consegui prosseguir com essa mensagem. Pode reformular o pedido para continuarmos o atendimento?"
        if code == "CMP":
            return "Não posso prosseguir com essa solicitação dessa forma. Posso ajudar com uma alternativa permitida."
        return "Não consegui processar essa mensagem. Pode reformular para eu continuar o atendimento?"

    async def input_guardrails(self, state):
        if state.get("session_ended") is True:
            answer = str(getattr(
                self.settings,
                "SESSION_ALREADY_ENDED_MESSAGE",
                "Este atendimento já foi encerrado. Inicie uma nova sessão para continuar.",
            ))
            await self.telemetry.event(
                "session.message.rejected_after_end",
                {"session_id": state.get("conversation_key") or state.get("session_id")},
            )
            return {
                "answer": answer,
                "final_answer": answer,
                "blocked": True,
                "session_control": "END_SESSION",
                "session_ended": True,
                "next_state": "SESSION_ENDED",
            }
        async with self.telemetry.span(
            "workflow.input_guardrails",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input=state.get("user_text"),
        ):
            history_texts = [m.get("content", "") for m in state.get("history", [])]
            guardrail_active_transaction = (
                state.get("active_transaction")
                if isinstance(state.get("active_transaction"), dict)
                else {}
            )
            guardrail_transaction_status = str(
                guardrail_active_transaction.get("status")
                or state.get("transaction_status")
                or ""
            ).strip().upper()
            pending_call = state.get("pending_tool_call") if isinstance(state.get("pending_tool_call"), dict) else {}
            if state.get("confirmation_required") and pending_call.get("tool_name"):
                guardrail_transaction_status = "AWAITING_CONFIRMATION"
            elif state.get("missing_parameters") and pending_call.get("tool_name"):
                guardrail_transaction_status = "COLLECTING_PARAMETERS"
            for mcp_result in reversed(list(state.get("mcp_results") or [])):
                if not isinstance(mcp_result, dict):
                    continue
                mcp_status = str(mcp_result.get("transaction_status") or "").strip().upper()
                if mcp_status in {"COLLECTING_PARAMETERS", "AWAITING_CONFIRMATION"}:
                    guardrail_transaction_status = mcp_status
                    break
            await self.observer.emit_grl(
                "001",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "phase": "input",
                },
                component="workflow.input_guardrails.start",
            )
            sanitized, decisions = await self.guardrails.run_input(
                state["user_text"],
                {
                    **(state.get("context") or {}),
                    "history_texts": history_texts,
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "agent_profile": state.get("agent_profile") or {},
                    "transaction_status": guardrail_transaction_status,
                    "missing_parameters": list(state.get("missing_parameters") or []),
                    "active_transaction": guardrail_active_transaction,
                    "mcp_results": list(state.get("mcp_results") or []),
                },
            )
            for _decision in decisions:
                await self.guardrail_telemetry.evaluated("input", _decision)
                await self.observer.emit_grl(
                    "002" if _decision.allowed else "004",
                    {
                        "session_id": state.get("conversation_key") or state.get("session_id"),
                        "tenant_id": state.get("tenant_id"),
                        "agent_id": state.get("agent_id"),
                        "phase": "input",
                        "rail_code": getattr(_decision, "code", None),
                        "allowed": bool(_decision.allowed),
                        "reason": getattr(_decision, "reason", None),
                    },
                    component="workflow.input_guardrails.decision",
                )
                if not _decision.allowed:
                    await self.guardrail_telemetry.blocked("input", _decision)
            await self.telemetry.event(
                "guardrails.input.completed",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "decisions": [d.model_dump() for d in decisions],
                },
            )
            await self.observer.emit_grl(
                "009",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "phase": "input",
                    "blocked": any(not d.allowed for d in decisions),
                    "decision_count": len(decisions),
                },
                component="workflow.input_guardrails.final",
            )
            if any(not d.allowed for d in decisions):
                # Input blocks stop routing/tools. Keep the internal reason in telemetry,
                # create a safe user-facing message, then send it through output guardrails.
                user_message = self._input_guardrail_user_message(decisions, state, sanitized)
                return {
                    "sanitized_input": sanitized,
                    "answer": user_message,
                    "final_answer": None,
                    "guardrail_decisions": [d.model_dump() for d in decisions],
                    "route": "blocked",
                    "intent": "input_guardrail_blocked",
                    "route_decision": {
                        "route": "blocked",
                        "agent": None,
                        "intent": "input_guardrail_blocked",
                        "confidence": 1.0,
                        "reason": "Entrada interrompida por guardrail antes do roteamento.",
                        "method": "guardrail",
                        "next_state": state.get("next_state"),
                        "handoff": False,
                        "metadata": {},
                        "domain": state.get("domain"),
                        "mcp_tools": [],
                    },
                    "mcp_tools": [],
                    "mcp_results": [],
                    "judge_results": [],
                    "blocked": True,
                }
            return {
                "sanitized_input": sanitized,
                "guardrail_decisions": [d.model_dump() for d in decisions],
                "blocked": False,
            }

    async def routing_decision(self, state):
        mode = getattr(self.settings, "ROUTING_MODE", "router")
        async with self.telemetry.span(
            "workflow.routing_decision",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={
                "mode": mode,
                "text": state.get("sanitized_input") or state.get("user_text"),
                "previous_state": state.get("next_state"),
            },
        ):
            if mode == "supervisor":
                plan = await self.supervisor.route_plan(state)
                await self.langgraph_telemetry.edge("routing_decision", "supervisor_agent", state, {"method": "supervisor", "intent": plan.intent, "confidence": plan.confidence})
                return {
                    "route": "supervisor_agent",
                    "intent": plan.intent,
                    "supervisor_plan": {
                        "agents": plan.agents,
                        "intent": plan.intent,
                        "confidence": plan.confidence,
                        "reason": plan.reason,
                        "metadata": plan.metadata,
                    },
                    "route_decision": {
                        "route": "supervisor_agent",
                        "agent": "supervisor",
                        "intent": plan.intent,
                        "confidence": plan.confidence,
                        "reason": plan.reason,
                        "method": "supervisor",
                        "metadata": plan.metadata,
                    },
                }

            decision = await self.router.route(state)
            cognitive = (decision.metadata or {}).get("cognitive")
            cognitive_delegate_agents = list((cognitive or {}).get("delegate_agents") or [])
            cognitive_protocol = str((cognitive or {}).get("protocol") or "")
            effective_route = decision.route
            cognitive_supervisor_plan = None
            compiled_execution = (cognitive or {}).get("compiled_execution") or {}
            if (cognitive or {}).get("execution_mode") == "dynamic" and compiled_execution.get("route"):
                effective_route = str(compiled_execution.get("route"))
            if cognitive_protocol in {"specialist_fanout", "debate"} and len(cognitive_delegate_agents) > 1:
                effective_route = "supervisor_agent"
                cognitive_supervisor_plan = {
                    "agents": cognitive_delegate_agents,
                    "intent": decision.intent,
                    "confidence": decision.confidence,
                    "reason": (cognitive or {}).get("reason") or "Plano cognitivo multi-especialista.",
                    "metadata": {
                        "cognitive_protocol": cognitive_protocol,
                        "execution_mode": (cognitive or {}).get("execution_mode", "bounded"),
                        "compiled_execution": compiled_execution,
                        "source": "cognitive_router",
                    },
                }
            if cognitive:
                await self.telemetry.event(
                    "router.cognitive.execution",
                    {
                        "session_id": state.get("conversation_key") or state.get("session_id"),
                        "agent_id": state.get("agent_id"),
                        "protocol": cognitive.get("protocol"),
                        "execution_mode": cognitive.get("execution_mode"),
                        "compiled_execution": compiled_execution,
                        "base_route": decision.route,
                        "effective_route": effective_route,
                        "delegate_agents": cognitive_delegate_agents,
                    },
                )
            await self.langgraph_telemetry.edge("routing_decision", decision.route, state, {"method": getattr(decision, "method", None), "intent": decision.intent, "confidence": decision.confidence})
            await self.observer.emit_ic(
                "ROUTE_SELECTED",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "route": effective_route,
                    "intent": decision.intent,
                    "confidence": decision.confidence,
                    "method": getattr(decision, "method", None),
                    "cognitive_protocol": cognitive_protocol,
                    "execution_mode": (cognitive or {}).get("execution_mode"),
                },
                component="workflow.routing_decision",
            )
            return {
                "route": effective_route,
                "intent": decision.intent,
                "route_decision": decision.model_dump(mode="json"),
                "domain": decision.domain,
                "mcp_tools": decision.mcp_tools,
                "next_state": decision.next_state,
                "active_agent": decision.agent,
                "route_bypassed": decision.method == "continuity",
                "session_control": (decision.metadata or {}).get("session_control", ""),
                "human_handoff_requested": (decision.metadata or {}).get("session_control") == "HUMAN_HANDOFF",
                "session_ended": (decision.metadata or {}).get("session_control") == "END_SESSION",
                "continuity_signal": {
                    "decision": (decision.metadata or {}).get("continuity_decision"),
                    "confidence": decision.confidence if decision.method == "continuity" else None,
                    "reason": decision.reason if decision.method == "continuity" else None,
                    "profile": (decision.metadata or {}).get("continuity_profile"),
                } if decision.method == "continuity" else {},
                "pending_topics": (
                    (decision.metadata or {}).get("multi_intent_plan", {}).get("operations", [])[1:]
                    if (decision.metadata or {}).get("multi_intent_plan")
                    else list(state.get("pending_topics") or [])
                ),
                # Durable correlation for the primary operation. route_decision
                # is replaced by state routing on confirmation/resume turns.
                "multi_intent_plan": (
                    (decision.metadata or {}).get("multi_intent_plan")
                    or state.get("multi_intent_plan")
                    or {}
                ),
                "cognitive_plan": cognitive or {},
                "supervisor_plan": cognitive_supervisor_plan or state.get("supervisor_plan") or {},
            }

    async def billing_agent(self, state):
        async with self.telemetry.span(
            "workflow.agent.billing",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={"intent": state.get("intent")},
        ):
            return await self.billing.run(state)

    async def product_agent(self, state):
        async with self.telemetry.span(
            "workflow.agent.product",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={"intent": state.get("intent")},
        ):
            return await self.product.run(state)

    async def orders_agent(self, state):
        async with self.telemetry.span(
            "workflow.agent.orders",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={"intent": state.get("intent")},
        ):
            return await self.orders.run(state)

    async def support_agent(self, state):
        async with self.telemetry.span(
            "workflow.agent.support",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={"intent": state.get("intent")},
        ):
            return await self.support.run(state)

    async def supervisor_agent(self, state):
        """Executa um ou mais agentes no modo supervisor e consolida a resposta.

        Este nó mantém o desenho de supervisor sem obrigar o restante do workflow
        a conhecer quantos agentes foram acionados. Cada execução especializada
        recebe o mesmo estado, mas com route/active_agent atualizados.
        """
        plan = state.get("supervisor_plan") or {}
        agents = plan.get("agents") or ["billing_agent"]
        handlers = {
            "billing_agent": self.billing.run,
            "product_agent": self.product.run,
            "orders_agent": self.orders.run,
            "support_agent": self.support.run,
        }
        partials = []
        mcp_results = []
        async with self.telemetry.span(
            "workflow.supervisor_agent",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={"agents": agents, "intent": state.get("intent")},
        ):
            for agent_name in agents:
                handler = handlers.get(agent_name)
                if handler is None:
                    continue
                child_state = {**state, "route": agent_name, "active_agent": agent_name}
                result = await handler(child_state)
                partials.append({"agent": agent_name, "answer": result.get("answer", "")})
                mcp_results.extend(result.get("mcp_results") or [])

        if len(partials) == 1:
            answer = partials[0]["answer"]
        else:
            joined = "\n\n".join(f"{p['agent']}: {p['answer']}" for p in partials)
            answer = (
                "[Supervisor] Consolidação de múltiplos agentes acionados.\n"
                f"{joined}"
            )
        return {
            "answer": answer,
            "supervisor_results": partials,
            "agent_responses": partials,
            "mcp_results": mcp_results,
            "next_state": "SUPERVISOR_ACTIVE",
        }

    async def handoff(self, state):
        async with self.telemetry.span("workflow.handoff", session_id=state.get("session_id")):
            target = (state.get("route_decision") or {}).get("metadata", {}).get("target_agent")
            answer = (
                "Vou redirecionar sua solicitação para o especialista correto. "
                f"Destino sugerido: {target or 'agente especializado'}."
            )
            return {"answer": answer}

    async def human_handoff(self, state):
        session_id = state.get("conversation_key") or state.get("session_id")
        async with self.telemetry.span("workflow.human_handoff", session_id=session_id):
            answer = str(getattr(self.settings, "HUMAN_HANDOFF_MESSAGE", "Vou encaminhar seu atendimento para uma pessoa."))
            await self.telemetry.event(
                "session.human_handoff.requested",
                {
                    "session_id": session_id,
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "reason": (state.get("route_decision") or {}).get("reason"),
                },
            )
            return {
                "answer": answer,
                "session_control": "HUMAN_HANDOFF",
                "human_handoff_requested": True,
                "session_ended": False,
                "next_state": "HUMAN_HANDOFF_REQUESTED",
            }

    async def end_session(self, state):
        session_id = state.get("conversation_key") or state.get("session_id")
        async with self.telemetry.span("workflow.end_session", session_id=session_id):
            answer = str(getattr(self.settings, "END_SESSION_MESSAGE", "Atendimento encerrado. Obrigado pelo contato."))
            await self.telemetry.event(
                "session.end.requested",
                {
                    "session_id": session_id,
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "reason": (state.get("route_decision") or {}).get("reason"),
                },
            )
            return {
                "answer": answer,
                "session_control": "END_SESSION",
                "session_ended": True,
                "human_handoff_requested": False,
                "next_state": "SESSION_ENDED",
            }

    async def output_supervisor(self, state):
        """Valida a resposta candidata com o OutputSupervisor corporativo.

        Este nó não substitui o roteador/supervisor multiagente. Ele roda após o
        agente gerar `answer` e antes dos judges/persistência, produzindo campos
        supervisor_* no state e eventos GRL.001..GRL.009 via AgentObserver.
        """
        drained = await drain_pending_topics(
            state,
            str(state.get("answer") or ""),
            {
                "billing_agent": self.billing.run,
                "product_agent": self.product.run,
                "orders_agent": self.orders.run,
                "support_agent": self.support.run,
            },
        )
        candidate = drained.answer
        if not bool(getattr(self.settings, "ENABLE_OUTPUT_SUPERVISOR", True)):
            return {
                "answer": candidate,
                "final_answer": candidate,
                "pending_topics": drained.pending_topics,
                "handled_topics": drained.handled_topics,
                "agent_responses": drained.agent_responses,
                "operation_results": drained.operation_results,
                "mcp_results": drained.mcp_results,
                "rag_results": drained.rag_results,
                "output_guardrails_already_applied": False,
                "supervisor_action": "disabled",
                "supervisor_attempt": int(state.get("supervisor_attempt", 0)),
                **drained.state_patch,
            }

        context = {
            **(state.get("context") or {}),
            "evidence": (list(drained.mcp_results) + list(drained.rag_results)) or (state.get("context") or {}).get("evidence"),
            "tool_result": drained.mcp_results or (state.get("context") or {}).get("tool_result"),
            "tool_executed": any(isinstance(item, dict) and item.get("ok") for item in drained.mcp_results),
            "mcp_results": drained.mcp_results,
            "tenant_id": state.get("tenant_id"),
            "agent_id": state.get("agent_id"),
            "session_id": state.get("conversation_key") or state.get("session_id"),
            "route": state.get("route"),
            "intent": state.get("intent"),
            "supervisor_attempt": int(state.get("supervisor_attempt", 0)),
        }
        async with self.telemetry.span(
            "workflow.output_supervisor",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input=candidate,
        ):
            decision = await self.output_supervisor_engine.evaluate(candidate, context)
            action = decision.action.value
            await self.telemetry.event(
                "output_supervisor.completed",
                {
                    "session_id": context["session_id"],
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "action": action,
                    "approved": decision.approved,
                    "guidance": decision.guidance,
                },
            )

            await self.observer.emit_ic(
                "IC.OUTPUT_SUPERVISOR_COMPLETED",
                {
                    "session_id": context["session_id"],
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "route": state.get("route"),
                    "intent": state.get("intent"),
                    "action": action,
                    "approved": decision.approved,
                    "result_count": len(decision.results),
                },
                component="workflow.output_supervisor",
            )

            if decision.action in {RailAction.ALLOW, RailAction.SANITIZE, RailAction.OBSERVE}:
                final_answer = decision.candidate
            elif decision.action == RailAction.HANDOVER:
                final_answer = "Vou encaminhar seu atendimento para continuidade com um especialista."
            else:
                final_answer = decision.fallback_message

            return {
                "answer": final_answer,
                "final_answer": final_answer,
                "supervisor_action": action,
                "supervisor_guidance": decision.guidance,
                "supervisor_attempt": int(state.get("supervisor_attempt", 0)) + (1 if decision.action == RailAction.RETRY else 0),
                "supervisor_handover_reason": decision.handover_reason,
                "output_supervisor_results": [
                    {
                        "code": r.code,
                        "action": r.action.value,
                        "reason": r.reason,
                        "guidance": r.guidance,
                        "metadata": r.metadata,
                    }
                    for r in decision.results
                ],
                "output_guardrails_already_applied": True,
                "pending_topics": drained.pending_topics,
                "handled_topics": drained.handled_topics,
                "agent_responses": drained.agent_responses,
                "operation_results": drained.operation_results,
                "mcp_results": drained.mcp_results,
                "rag_results": drained.rag_results,
                **drained.state_patch,
                "guardrail_decisions": state.get("guardrail_decisions", [])
                + [item for r in decision.results for item in (r.metadata or {}).get("legacy_decisions", [])],
            }

    async def output_guardrails(self, state):
        if state.get("output_guardrails_already_applied"):
            return {"final_answer": state.get("final_answer") or state.get("answer") or ""}

        async with self.telemetry.span(
            "workflow.output_guardrails",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input=state.get("answer"),
        ):
            await self.observer.emit_grl(
                "001",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "phase": "output",
                    "route": state.get("route"),
                    "intent": state.get("intent"),
                },
                component="workflow.output_guardrails.start",
            )
            final, decisions = await self.guardrails.run_output(
                state["answer"], state.get("context", {})
            )
            for _decision in decisions:
                await self.guardrail_telemetry.evaluated("output", _decision)
                await self.observer.emit_grl(
                    "002" if _decision.allowed else "004",
                    {
                        "session_id": state.get("conversation_key") or state.get("session_id"),
                        "tenant_id": state.get("tenant_id"),
                        "agent_id": state.get("agent_id"),
                        "phase": "output",
                        "rail_code": getattr(_decision, "code", None),
                        "allowed": bool(_decision.allowed),
                        "reason": getattr(_decision, "reason", None),
                    },
                    component="workflow.output_guardrails.decision",
                )
                if not _decision.allowed:
                    await self.guardrail_telemetry.blocked("output", _decision)
            await self.telemetry.event(
                "guardrails.output.completed",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "decisions": [d.model_dump() for d in decisions],
                },
            )
            await self.observer.emit_grl(
                "009",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "phase": "output",
                    "blocked": any(not d.allowed for d in decisions),
                    "decision_count": len(decisions),
                },
                component="workflow.output_guardrails.final",
            )
            return {
                "final_answer": final,
                "guardrail_decisions": state.get("guardrail_decisions", [])
                + [d.model_dump() for d in decisions],
            }

    async def judge(self, state):
        async with self.telemetry.span(
            "workflow.judge",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={"question": state.get("user_text"), "answer": state.get("final_answer")},
        ):
            judge_context = dict(state.get("context", {}) or {})
            judge_context["mcp_results"] = state.get("mcp_results", [])
            relevant_transaction_evidence = list(state.get("relevant_transaction_evidence") or [])
            judge_context["transaction_evidence"] = relevant_transaction_evidence
            current_evidence = list(state.get("mcp_results", []) or [])
            current_evidence.extend(state.get("rag_results", []) or [])
            current_evidence.extend(relevant_transaction_evidence)
            judge_context["evidence"] = current_evidence or judge_context.get("evidence")
            judge_context["route"] = state.get("route")
            judge_context["intent"] = state.get("intent")
            # Judge sampling must see the finalized transaction state. These
            # fields are populated by the agent/tool runtime before this node.
            for key in (
                "transaction_status",
                "confirmation_required",
                "confirmation_received",
                "tool_policy_result",
                "selected_tool_call",
                "pending_tool_call",
            ):
                judge_context[key] = state.get(key)
            judge_context["transactional_tools"] = [
                result.get("tool_name")
                for result in state.get("mcp_results", [])
                if isinstance(result, dict)
                and (
                    (result.get("metadata") or {}).get("operation_type") == "transactional"
                    or result.get("awaiting_confirmation")
                    or result.get("transaction_status")
                )
            ]
            results = await self.judges.evaluate_all(
                state["user_text"], state["final_answer"], judge_context
            )
            for _result in results:
                await self.judge_telemetry.evaluated(_result)
            await self.telemetry.event(
                "judges.completed",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "results": [r.model_dump() for r in results],
                },
            )
            return {"judge_results": [r.model_dump() for r in results]}

    async def supervisor_review(self, state):
        async with self.telemetry.span(
            "workflow.supervisor_review",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input=state.get("final_answer"),
        ):
            ok, answer = await self.supervisor.review(
                state["final_answer"], state.get("context", {})
            )
            await self.telemetry.event(
                "supervisor.review.completed",
                {"session_id": state.get("session_id"), "approved": ok},
            )
            return {"final_answer": answer if ok else answer}

    async def load_long_term_memory(self, state):
        """Carrega LTM antes do roteamento e mantém o resultado no estado.

        A carga explícita evita depender apenas do agente selecionado para realizar
        a recuperação e facilita o diagnóstico de identidade/namespace.
        """
        try:
            memories = await self.long_term_memory_manager.load(state)
            serialized = []
            context_lines = []
            for item in memories or []:
                if hasattr(item, "model_dump"):
                    data = item.model_dump(mode="json")
                elif hasattr(item, "__dict__"):
                    data = dict(item.__dict__)
                elif isinstance(item, dict):
                    data = dict(item)
                else:
                    data = {"value": str(item)}
                serialized.append(data)
                key = data.get("key") or data.get("memory_key") or data.get("category") or "memory"
                value = data.get("value") or data.get("memory_value")
                if value not in (None, ""):
                    context_lines.append(f"- {key}: {value}")

            return {
                "long_term_memories": serialized,
                "long_term_memory_context": "\n".join(context_lines),
            }
        except Exception as exc:
            await self.telemetry.event(
                "long_term_memory.load.failed",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "subject_key": state.get("long_term_memory_subject_key"),
                    "error": str(exc),
                },
            )
            return {
                "long_term_memories": [],
                "long_term_memory_context": "",
                "long_term_memory_load_error": str(exc),
            }

    async def persist_long_term_memory(self, state):
        try:
            result = await self.long_term_memory_manager.persist_turn(state)
            await self.telemetry.event(
                "long_term_memory.persist.completed",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "subject_key": state.get("long_term_memory_subject_key"),
                    "result": result,
                },
            )
            return {"long_term_memory_write_result": result}
        except Exception as exc:
            await self.telemetry.event(
                "long_term_memory.persist.failed",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "subject_key": state.get("long_term_memory_subject_key"),
                    "error": str(exc),
                },
            )
            return {"long_term_memory_write_result": {"saved": 0, "error": str(exc)}}

    async def persist(self, state):
        async with self.telemetry.span(
            "workflow.persist",
            session_id=state.get("conversation_key") or state.get("session_id"),
            input={"route": state.get("route"), "intent": state.get("intent")},
        ):
            await self.observer.emit_ic(
                "AGENT_COMPLETED",
                {
                    "session_id": state.get("conversation_key") or state["session_id"],
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "route": state.get("route"),
                    "intent": state.get("intent"),
                    "route_decision": state.get("route_decision"),
                    "judges": state.get("judge_results", []),
                    "mcp_tools": state.get("mcp_tools", []),
                    "mcp_results": state.get("mcp_results", []),
                    "rag_results": state.get("rag_results", []),
                    "transaction_evidence": state.get("relevant_transaction_evidence", []),
                },
            )

            await self.observer.emit_noc(
                "006",
                {
                    "session_id": state.get("conversation_key") or state["session_id"],
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "route": state.get("route"),
                    "intent": state.get("intent"),
                    "answer_chars": len(state.get("final_answer") or ""),
                },
                component="workflow.persist",
            )

            await self.telemetry.event(
                "agent.completed",
                {
                    "session_id": state.get("conversation_key") or state["session_id"],
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "route": state.get("route"),
                    "intent": state.get("intent"),
                    "answer_chars": len(state.get("final_answer") or ""),
                },
            )
            return state

    async def ainvoke(self, state):
        thread_id = state.get("conversation_key") or state["session_id"]
        config = {"configurable": {"thread_id": thread_id}}
        async with self.telemetry.span(
            "workflow.langgraph.ainvoke",
            session_id=state.get("conversation_key") or state.get("session_id"),
            user_id=state.get("context", {}).get("user_id"),
            input={"user_text": state.get("user_text")},
            tags=["langgraph", "agent-workflow", f"routing-mode:{getattr(self.settings, 'ROUTING_MODE', 'router')}",],
        ):
            await self.workflow_telemetry.started("agent_workflow", state)
            await self.observer.emit_noc(
                "001",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "channel_id": (state.get("context") or {}).get("channel"),
                    "message_id": (state.get("context") or {}).get("message_id"),
                    "ura_call_id": (state.get("context") or {}).get("ura_call_id"),
                },
                component="workflow.ainvoke",
            )
            await self.observer.emit_ic(
                "AGENT_STARTED",
                {
                    "session_id": state.get("conversation_key") or state.get("session_id"),
                    "tenant_id": state.get("tenant_id"),
                    "agent_id": state.get("agent_id"),
                    "channel_id": (state.get("context") or {}).get("channel"),
                    "message_id": (state.get("context") or {}).get("message_id"),
                    "user_text_chars": len(state.get("user_text") or ""),
                },
                component="workflow.ainvoke",
            )
            try:
                result = await self.graph.ainvoke(state, config=config)
                await self.workflow_telemetry.completed("agent_workflow", result)
                return result
            except Exception as exc:
                await self.workflow_telemetry.failed("agent_workflow", exc)
                await self.observer.emit_noc(
                    "005",
                    {
                        "session_id": state.get("conversation_key") or state.get("session_id"),
                        "tenant_id": state.get("tenant_id"),
                        "agent_id": state.get("agent_id"),
                        "error": str(exc),
                        "exception_type": exc.__class__.__name__,
                    },
                    component="workflow.ainvoke",
                )
                raise

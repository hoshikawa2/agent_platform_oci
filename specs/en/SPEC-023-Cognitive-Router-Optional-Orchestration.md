# SPEC-023 — Cognitive Router and Optional Topology Planning

**Status:** implemented in the framework and reference template

**Scope:** `libs/agent_framework/src/agent_framework/routing/cognitive_router.py`, `EnterpriseRouter`, `AgentWorkflow`, and `Tuning-Performance/Cognitive_Router`.

## 1. Objective and motivation

The Cognitive Router is an optional planning layer that selects **how execution should be organized** when the appropriate topology is not known in advance. It does not select an authorized agent, authorize tools, or execute business operations.

It allows an already-routed agent to use direct response, specialist fan-out, debate, iterative review, or a transactional workflow without forcing every agent to adopt cognitive behavior. Known business operations remain under deterministic workflows, confirmation, idempotency, and Saga.

## 2. Responsibilities and boundaries

| Layer / component | Responsibility | Does not do |
|---|---|---|
| Gateway | Normalizes transport, identity, session, and input contract | Does not choose cognitive topology or business rules |
| `EnterpriseRouter` | Resolves agent, intent, state, continuity, intent shift, route stickiness, multi-intent, and transaction precedence | Does not plan fan-out/debate/loop |
| `CognitiveRouter` | Plans an allowlisted topology after enterprise routing | Does not change agent, tool, or authorization |
| Graph / Supervisor | Executes the selected topology and coordinates specialists | Does not replace enterprise routing |
| Transaction Runtime | Controls parameters, confirmation, MCP, idempotency, Saga, compensation, and circuit breaker | Does not delegate authorization to the planner |
| Observability | Records decision, plan, method, confidence, risk, and correlation | Does not turn an event into authorization |

The Cognitive Router is in the routing layer, but it is **not a second agent router**. Agent and intent have already been resolved when it is called.

## 3. Architecture

```text
Gateway / Channel Gateway
        │ normalized message, identity, and session
        ▼
EnterpriseRouter
        │ RouteDecision: agent, intent, domain, mcp_tools, metadata
        │ workflow, transaction, continuity, and multi-intent precedence
        ▼
CognitiveEnterpriseRouter (opt-in)
        │ calls CognitiveRouter.plan(...)
        ▼
CognitiveRouter
        │ CognitivePlan: protocol, topology, risk, confidence, delegates
        ▼
AgentWorkflow / Graph / Supervisor
        │ executes topology and preserves state
        ▼
Transaction Runtime → MCP → Saga / compensation / evidence
```

`CognitiveEnterpriseRouter` calls `super().route(state)` first and only then adds `metadata["cognitive"]`. For `route_bypassed` or `workflow_resume`, the original decision is preserved.

## 4. Contracts

### 4.1 `CognitiveProtocol`

```python
@dataclass(frozen=True)
class CognitiveProtocol:
    protocol_id: str
    topology: str
    description: str
    risk: str = "low"
    transactional: bool = False
```

The application owns the protocol catalog. The model cannot invent an unregistered protocol.

### 4.2 `CognitivePlan`

```python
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
```

`as_dict()` serializes the plan for `RouteDecision.metadata` and telemetry.

### 4.3 `RouteDecision` extension

The existing decision remains valid and receives only an additional plan:

```python
decision.metadata["cognitive"] = {
    "protocol": "specialist_fanout",
    "topology": "supervisor_fanout",
    "confidence": 0.92,
    "risk": "medium",
    "approval_required": False,
    "capabilities": [],
    "delegate_agents": ["billing_agent", "product_agent"],
    "reason": "The multi-intent plan contains more than one authorized specialist.",
    "method": "heuristic"
}
```

`agent`, `intent`, `domain`, and `mcp_tools` remain enterprise decision fields and are not overwritten by the cognitive plan.

## 5. Code-level opt-in and compatibility

No global flag or YAML `route_planner` declaration is required.

```python
from agent_framework.routing.cognitive_router import CognitiveEnterpriseRouter, CognitiveRouter

workflow = AgentWorkflow(
    settings,
    llm=llm,
    telemetry=telemetry,
    router=CognitiveEnterpriseRouter(
        settings,
        llm=llm,
        telemetry=telemetry,
        cognitive_router=CognitiveRouter(llm=llm, telemetry=telemetry, semantic=True),
    ),
)
```

Applications that continue to instantiate `EnterpriseRouter` remain unchanged.

## 6. Default protocols and behavior

| Protocol | Topology | Recommended use | Risk |
|---|---|---|---|
| `direct_response` | `single_agent` | simple read-only query | low |
| `specialist_fanout` | `supervisor_fanout` | independent specialist work | medium |
| `debate` | `debate_and_judge` | critical comparison and alternatives | medium |
| `loop_validation` | `iterative_review` | iterative review or diagnosis | medium |
| `transactional_workflow` | `deterministic_transaction` | effectful operation with parameters | high |
| `approval_gated_execution` | `approval_interrupt` | execution held for explicit consent | high |

The deterministic precedence is: pending transaction/confirmation or write intent; multi-intent specialists; comparison language; revision language; direct response. A read-only MCP query does not automatically become transactional.

## 7. Semantic planning and fail-safe

With `semantic=True`, the model receives the sanitized message, the already selected agent and intent, and registered protocol descriptions. It may return only `protocol`, `confidence`, and `reason`.

Invalid JSON, an unknown protocol, low confidence, timeout, provider failure, or missing LLM returns to deterministic heuristics. `approval_required` is a planning signal, not user consent and not tool authorization.

## 8. Integration with existing features

| Feature | Integration effect |
|---|---|
| Intent shift | resolved before cognitive planning |
| Route stickiness | can still retain or preempt the active agent |
| Multi-intent | supplies authorized operations and specialists for fan-out |
| Parameter extraction | remains in `EnterpriseRouter` / runtime |
| Clarification | still requests missing data before execution |
| Supervisor | consolidates fan-out/debate when the graph uses it |
| Confirmation | remains required for effectful operations |
| MCP policy | still authorizes and selects tools |
| Saga | still coordinates transactional compensation |
| Circuit breaker | still protects integrations according to implementation |
| Observability | receives a correlated planning event |

## 9. Reference flows

### 9.1 Invoice and plan comparison

```text
message → EnterpriseRouter → MultiIntentPlanner (billing + product)
        → CognitiveRouter: specialist_fanout
        → Supervisor → consolidated answer with specialist evidence
```

### 9.2 Iterative diagnosis

```text
message → EnterpriseRouter → CognitiveRouter: loop_validation
        → graph: analysis → review → stopping criterion
```

### 9.3 Order return

```text
message → EnterpriseRouter: transactional intent
        → CognitiveRouter: transactional_workflow
        → clarification/parameters → confirmation → MCP/Saga runtime
```

## 10. Observability

The planner emits `router.cognitive.plan` with session, agent, intent, protocol, topology, confidence, risk, capabilities, delegates, method, and reason. The event is not authorization. Correlate `session_id`, `message_id`, `workflow_id`, `agent_id`, `trace_id`, and `turn_id`, while excluding credentials and unnecessary personal data.

## 11. Limits and non-goals

This SPEC does not create a second agent catalog, LLM-based authorization, MCP execution inside the planner, a replacement for Supervisor/LangGraph, a new Saga mechanism, a silent fallback to an unknown agent, or mandatory cognitive behavior for legacy agents.

Cognitive planning can increase latency, cost, debugging surface, and ambiguity in failure attribution. Use it only when topology uncertainty justifies that cost.

## 12. Acceptance criteria

1. Legacy `EnterpriseRouter` agents receive no cognitive metadata.
2. `CognitiveEnterpriseRouter` preserves enterprise agent, intent, domain, and tools.
3. Read-only MCP queries are not automatically transactional.
4. Pending transactions and confirmation take precedence over debate/fan-out.
5. Authorized multi-intent specialists produce `specialist_fanout`.
6. Comparison produces `debate` without an active transaction.
7. Review requests produce `loop_validation`.
8. Semantic mode selects only allowlisted protocols.
9. Invalid or failed semantic output uses deterministic fallback.
10. The planner executes no MCP call.
11. `router.cognitive.plan` is emitted with correlation fields.
12. Paused workflows and `route_bypassed` preserve the original decision.

## 13. References

- [Cognitive Router template](../../Tuning-Performance/Cognitive_Router/README.md)
- [Portuguese SPEC-023](../SPEC-023-Cognitive-Router-Optional-Orchestration.md)
- [Agent Runtime](SPEC-002-Agent-Runtime.md)
- [Canonical Contracts](SPEC-012-Canonical-Contracts.md)
- [Transactional Saga](SPEC-021-Transactional-Saga.md)
- [Timeouts and Resilience](SPEC-022-Timeouts-and-Resilience.md)
- [EnterpriseRouter](../../libs/agent_framework/src/agent_framework/routing/enterprise_router.py)
- [Cognitive Router](../../libs/agent_framework/src/agent_framework/routing/cognitive_router.py)
- [Agent Graph](../../templates/agent_template_backend/app/workflows/agent_graph.py)

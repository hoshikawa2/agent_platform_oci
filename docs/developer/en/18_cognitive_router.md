# Cognitive Router — developer guide

## Purpose

The Cognitive Router is an optional topology-planning layer. It receives the decision already produced by `EnterpriseRouter` and may add an allowlisted execution plan when the shape of the response is not known in advance.

It does not replace enterprise routing, the supervisor, LangGraph, parameter extraction, clarification, transactional workflows, MCP, Saga, or the circuit breaker.

## When to use it

Use it for research, iterative diagnosis, comparison, specialist composition, read-only fan-out, controlled debate, and review flows whose topology may vary within a registered allowlist.

For cancellation, payment, return, contracting, plan changes, and other mutable operations, prefer deterministic workflows and keep the `bounded` mode.

## Architecture

```text
message
  -> EnterpriseRouter
  -> precedence, state, intent shift and parameters
  -> optional CognitiveRouter
  -> CognitivePlan
  -> CognitiveCompiler (dynamic mode only)
  -> AgentWorkflow / supervisor / transactional workflow
```

`EnterpriseRouter` remains responsible for agent, intent, continuity, and precedence. The Cognitive Router only enriches the decision with an allowed topology.

## Components and contracts

### `CognitiveProtocol`

An application-registered topology contract containing identifier, topology, description, risk, and transactional status.

### `CognitivePlan`

The logical plan produced by the router. It contains protocol, topology, confidence, risk, approval requirement, capabilities, delegated agents, rationale, and decision method.

### `CognitiveRouter`

Plans the execution shape without selecting arbitrary tools, permissions, or agents. Deterministic rules may be combined with an LLM, but the model can only choose among registered protocols.

### `CognitiveEnterpriseRouter`

The opt-in adapter that runs the legacy `EnterpriseRouter` and then adds a cognitive plan when the turn is not a bypass, confirmation, or workflow-resume case.

### `CognitiveCompiledExecution`

The concrete allowed execution: protocol, entrypoint, route, maximum parallelism, maximum iterations, and transactional flag.

### `CognitiveCompiler`

Converts a `CognitivePlan` into a `CognitiveCompiledExecution` using only registered builders. It never creates agents, tools, permissions, or authorizations.

## Execution modes

### Controlled mode — default

```python
router = CognitiveRouter(
    llm=llm,
    telemetry=telemetry,
    semantic=True,
    execution_mode="bounded",
)
```

`bounded` preserves allowlisted planning and predictable behavior. It is the recommended mode for enterprise agents and high-risk operations.

### Dynamic mode — explicit opt-in

```python
router = CognitiveRouter(
    llm=llm,
    telemetry=telemetry,
    semantic=True,
    execution_mode="dynamic",
)
```

In `dynamic` mode, `CognitiveCompiler` binds the selected protocol to a builder that was registered in advance. Automation does not authorize arbitrary topology creation.

Default builders:

| Protocol | Entrypoint | Default limit |
|---|---|---|
| `direct_response` | agent | one execution |
| `specialist_fanout` | supervisor | up to four specialists |
| `debate` | supervisor | up to four specialists and two iterations |
| `loop_validation` | supervisor | up to three iterations |
| `transactional_workflow` | workflow | deterministic workflow |
| `approval_gated_execution` | workflow | explicit approval |

## Precedence and safety

Before the Cognitive Router runs, the runtime must resolve paused workflows, active transactions, confirmation, parameter collection, interruption, explicit intent changes, and semantic continuity. A cognitive plan cannot override these decisions.

If a protocol has no builder, the LLM response is invalid, or confidence is insufficient, the framework returns to the deterministic path. In transactional operations, confirmation, idempotency, MCP, Saga, compensation, and circuit breaking remain runtime responsibilities.

## Implementation example

```python
from agent_framework.routing.cognitive_router import (
    CognitiveEnterpriseRouter,
    CognitiveRouter,
)

workflow = AgentWorkflow(
    settings=settings,
    router=CognitiveEnterpriseRouter(
        settings,
        llm=llm,
        telemetry=telemetry,
        cognitive_router=CognitiveRouter(
            llm=llm,
            telemetry=telemetry,
            execution_mode="bounded",
        ),
    ),
)
```

To enable dynamic compilation, change only `execution_mode` to `"dynamic"` after reviewing the builders and domain limits.

## Available templates

- `Tuning-Performance/Cognitive_Router`: controlled template and recommended starting point.
- `Tuning-Performance/Cognitive_Router_Dynamic`: dynamic opt-in example with fan-out, debate, validation loop, and compiler tests.
- `Tuning-Performance/Orchestrator_Agent`: reference for agent composition and delegation.

## Testing

1. Install the template dependencies.
2. Configure the LLM profile and required MCP servers.
3. Start the backend with `uvicorn app.main:app --host 0.0.0.0 --port 8000`.
4. Test a read-only request and inspect the `CognitivePlan`.
5. Test a transactional request and verify that transactional precedence still wins.
6. In the dynamic template, inspect `compiled_execution` and validate its entrypoint, route, and limits.

## Troubleshooting

Inspect route events, selected protocol, decision method, `execution_mode`, builder, and compiled limits. When a loop, repeated request, or unexpected agent switch occurs, first inspect `EnterpriseRouter` precedence, semantic continuity, and transactional state; do not automatically attribute the problem to the compiler.

## References

- [SPEC-023 — optional Cognitive Router](../../../specs/SPEC-023-Cognitive-Router-Optional-Orchestration.md)
- [SPEC-024 — dynamic execution mode](../../../specs/SPEC-024-Cognitive-Dynamic-Execution-Mode.md)
- [Feature reference in English](../../features/en/20_cognitive_router.md)

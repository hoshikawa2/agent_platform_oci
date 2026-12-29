# Feature 20 — Cognitive Router

## What it is

The Cognitive Router is an optional topology planner. After enterprise routing identifies the agent, intent, and state, it may select a registered protocol to organize execution.

## What it does not do

It does not replace `EnterpriseRouter`, authorize actions, create tools, change domain-agent ownership, or bypass confirmation, parameters, Saga, MCP, or the circuit breaker.

## Components

- `CognitiveProtocol`: catalog of allowed topologies.
- `CognitivePlan`: logical plan with protocol, risk, confidence, and delegations.
- `CognitiveRouter`: optional planner.
- `CognitiveEnterpriseRouter`: opt-in enterprise-router integration.
- `CognitiveCompiler`: safe plan compiler used by dynamic mode.
- `CognitiveCompiledExecution`: contract for the concrete bounded execution.

## Modes

`bounded` is the default and should be used for enterprise operations. `dynamic` is a code-level opt-in that lets the compiler bind protocols to registered builders. Both modes respect runtime precedence.

## Available protocols

`direct_response`, `specialist_fanout`, `debate`, `loop_validation`, `transactional_workflow`, and `approval_gated_execution`.

## Recommended use

Use it for research, comparison, diagnosis, and specialist composition. Use deterministic workflows for known mutable operations.

## Documentation

- [Cognitive Router developer guide](../../developer/en/18_cognitive_router.md)
- [SPEC-023](../../../specs/SPEC-023-Cognitive-Router-Optional-Orchestration.md)
- [SPEC-024](../../../specs/SPEC-024-Cognitive-Dynamic-Execution-Mode.md)
- [Controlled template](../../../Tuning-Performance/Cognitive_Router/README.md)
- [Dynamic template](../../../Tuning-Performance/Cognitive_Router_Dynamic/agent_template_backend/README.md)

# SPEC-024 — Cognitive Dynamic Execution Mode

**Status:** implemented as an optional framework and reference-template mode

**Scope:** `CognitiveRouter`, `CognitiveCompiler`,
`CognitiveCompiledExecution`, `CognitiveEnterpriseRouter`, `AgentWorkflow`,
and `Tuning-Performance/Cognitive_Router_Dynamic`.

## 1. Objective

Add optional cognitive automation without changing legacy agents or turning a
cognitive plan into business authorization.

| Mode | Behavior | Recommended use |
|---|---|---|
| `bounded` | Produces a `CognitivePlan`; the application executes through known components. | Enterprise production, transactions, and high-risk agents. |
| `dynamic` | Compiles the plan into a registered executor with parallelism and iteration limits. | Research, comparison, diagnosis, and exploratory composition. |

The default is `bounded`.

## 2. Safety principles

Dynamic mode is bounded automation, not arbitrary agent generation. The
compiler only selects application-registered builders, never creates agents or
tools from user text, does not replace confirmation or MCP policy, applies
parallelism and iteration limits, returns `bounded_fallback` when a builder is
missing, and records the compiled execution for audit and debugging.

## 3. Architecture

```text
Gateway → EnterpriseRouter → CognitiveRouter(execution_mode)
        → CognitivePlan → CognitiveCompiler (dynamic only)
        → registered builder → AgentWorkflow / Supervisor / Workflow
        → transaction runtime, MCP, and observability
```

`EnterpriseRouter` remains responsible for agent, intent, state, continuity,
parameters, multi-intent, and transaction precedence.

## 4. Contracts

`CognitiveCompiler` accepts an optional mapping:

```text
protocol_id → (entrypoint, max_parallel, max_iterations)
```

The resulting `CognitiveCompiledExecution` contains `protocol_id`,
`entrypoint`, `route`, `max_parallel`, `max_iterations`, and `transactional`.
The object is serialized under
`RouteDecision.metadata["cognitive"]["compiled_execution"]`.

Example:

```python
CognitiveRouter(
    semantic=True,
    execution_mode="dynamic",
    compiler=CognitiveCompiler(builders={
        "direct_response": ("agent", 1, 1),
        "specialist_fanout": ("supervisor_agent", 3, 1),
        "debate": ("supervisor_agent", 2, 2),
    }),
)
```

Accepted modes are `bounded` and `dynamic`. Any other value must fail during
initialization.

## 5. Precedence, compatibility, and transactions

Paused workflows, parameter collection, confirmation, abandonment, intent
shift, and continuity retain precedence. For a transaction, the compiler may
select the workflow entrypoint, but the transaction runtime still validates
parameters, policy, consent, MCP, Saga, compensation, and circuit breakers.

Legacy `EnterpriseRouter` users remain compatible. `bounded` preserves the
previous Cognitive Router contract. `dynamic` must be explicitly selected in
code and should be versioned with the workflow builders.

## 6. Acceptance criteria

1. The default is `bounded`.
2. `bounded` does not emit `compiled_execution`.
3. `dynamic` compiles only registered protocols.
4. Missing builders produce controlled fallback, never arbitrary execution.
5. Fan-out and loop limits are respected.
6. Dynamic transactions still require explicit confirmation.
7. Agent and intent remain owned by `EnterpriseRouter`.
8. Semantic-model failure does not bypass the safe executor.
9. Legacy agents continue to operate without the new class.

## 7. Reference template

The executable example is in
`Tuning-Performance/Cognitive_Router_Dynamic/agent_template_backend`. Its
README documents installation, builders, implementation, HTTP testing,
fallback, and the decision between bounded and dynamic modes.

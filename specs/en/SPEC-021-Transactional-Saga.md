# SPEC-021 — Transactional Saga

**Scope:** workflow runtime, tool policies, MCP catalog, compensating execution and evidence. This specification describes the implementation in the December 2, 2026 package; additional production requirements are identified separately.

## 1. Contracts and responsibilities

- In the example, routing selects `retail_checkout` and `orders_agent`. The logical `concluir_checkout` tool collects `cart_id` and `amount` and requires explicit confirmation.
- The runtime uses `execution.mode: saga` in `config/tool_policies.yaml`. `WorkflowToolExecutor` resolves the active or numeric version and validates `saga.enabled`, transactional policy, `confirmed is True`, and referenced tools. LLM inference does not replace confirmation.
- `WorkflowDefinition` contains `saga.enabled`, `saga.failure_strategy: compensate`, `nodes`, `edges`, `side_effect` and `compensation`. A side-effecting step requires compensation; Saga graphs cannot contain cycles. Retry is a step property, not a graph cycle.
- `mcp_tool` is a framework action. Domain actions use the action registry. Compensation tools must be active, `internal` and require no new confirmation. MCP write steps must be `transactional` or `internal`.
- Execution inherits parent workflow confirmation authority via `runtime_context.workflow_authorization`; the runtime propagates `confirmed` to nested calls that require it. Domain services must preserve business authorization, idempotency and consistency.

## 2. Flow and state

```text
Intent → logical tool → parameter collection → explicit confirmation
 → WorkflowToolExecutor → catalog and definition validation
 → reserve → charge → validate → SUCCEEDED
                              └→ error → ROLLING_BACK
                                 → refund → release
                                 → COMPENSATED / COMPENSATION_FAILED
```

The reverse sequence above applies when `validate` fails after successful reservation and payment. Rollback visits only completed steps that have compensation, in reverse order. If `charge` fails before being recorded as completed, only `reserve` is compensated. An `ok: false` result or an exception after configured attempts can trigger compensation. Each compensation allows `retry + 1` attempts; exhausting one does not prevent attempts for the remaining steps.

| Field | Meaning |
|---|---|
| `workflow_execution_id` / `execution_id` | Execution identity; `execution_id` is used as the workflow LangGraph `thread_id` |
| `workflow_name`, `workflow_version` | Resolved workflow identity and version |
| `saga.status` | `RUNNING`, `ROLLING_BACK`, `SUCCEEDED`, `COMPENSATED`, `COMPENSATION_FAILED` |
| `saga.completed_steps` | Completed steps with compensation |
| `saga.current_step`, `saga.current_compensation` | Current step/phase and idempotency key |
| `saga.failed_step`, `saga.error` | Original failure |
| `saga.compensation_trace`, `saga.compensation_errors` | Per-step compensation outcomes and errors |
| `WorkflowRunResult.status` | `COMPLETED` on success; `FAILED` after rollback even if fully compensated |

The idempotency key is SHA-256 of `execution_id:workflow_name:workflow_version:step_id:phase`, using `forward` and `compensate` phases. It is stable within the same execution/step/phase. A new execution generates a different key; a retry is not a new purchase.

## 3. Configuration

Enable `ENABLE_TRANSACTIONAL_WORKFLOWS=true` and `WORKFLOWS_PATH=./workflows` in the template. The definition is in `checkout_saga.v1.yaml`; `checkout_saga.active.yaml` points to version 1. The `concluir_checkout` policy uses `version: active`. Keep catalog, routing, mapping and MCP server aligned. See the executable example in the [implementation guide](../../docs/features/en/17_transactional_saga.md).

## 4. Observability and result contract

The runtime emits `IC.TRANSACTIONAL_WORKFLOW_STARTED` and `IC.TRANSACTIONAL_WORKFLOW_COMPLETED` or `IC.TRANSACTIONAL_WORKFLOW_FAILED`. The terminal event includes `execution_mode`, `execution_id`, `workflow_name`, `workflow_version`, `status`, `error` and, when available, `saga_status`, `saga_failed_step`, `saga_completed_steps`, `saga_compensation_trace`, `saga_compensation_errors`. Correlate with `request_id`, `trace_id`, `session_id`, `message_id` and MCP evidence. Compensation state is also exposed in `saga_execution` and result `workflow_state.saga`. Do not require standalone IC events named `COMPENSATED` or `COMMITTED`: those are not the current code contract. `FAILED` alone does not prove refund or release.

## 5. Limits and production requirements

Saga provides semantic compensation, not distributed ACID rollback. The MCP demo stores reservations and payments in memory. Production deployments must persist idempotency, effects and evidence, configure durable checkpoints, reconcile ambiguous effects (timeout after dispatch, process failure or network failure) before retrying/compensating, and escalate compensation failure for operational recovery. The current version does not demonstrate automatic compensation of a step that took effect but was not recorded as completed, or guaranteed recovery after a crash at any point. Do not treat transport timeout as proof of no execution. Do not use best-effort analytics as a financial ledger.

## 6. Acceptance criteria

| Scenario | Expected validation |
|---|---|
| No confirmation | Saga does not start; no write |
| Invalid definition / inactive tool | Validation fails before effects |
| Reserve, charge and validate succeed | `COMPLETED` / `SUCCEEDED`; no compensation |
| Final validation rejects after payment | `FAILED` / `COMPENSATED`; refund before release |
| Compensation attempts exhausted | `FAILED` / `COMPENSATION_FAILED`; errors and attempts recorded |
| Retry within same execution | Stable key per step/phase; idempotent domain service |
| Ambiguous side-effect timeout | No unverified success/rollback claim; production reconciliation required |

## 7. References

- [Workflow runtime](../../libs/agent_framework/src/agent_framework/workflows/runtime.py), [models](../../libs/agent_framework/src/agent_framework/workflows/models.py), [policy executor](../../libs/agent_framework/src/agent_framework/workflows/tool_executor.py), [agent runtime](../../libs/agent_framework/src/agent_framework/runtime/agent_runtime.py).
- [Example workflow](../../templates/agent_template_backend/workflows/checkout_saga.v1.yaml), [policies](../../templates/agent_template_backend/config/tool_policies.yaml), [demo MCP services](../../mcp/servers/retail_mcp_server/saga_services.py).
- [SPEC-002 — Runtime](SPEC-002-Agent-Runtime.md), [SPEC-004 — MCP](SPEC-004-MCP-Gateway.md), [SPEC-007 — Observability](SPEC-007-Observability.md), [SPEC-022 — Timeouts and resilience](SPEC-022-Timeouts-and-Resilience.md).
- [Portuguese version](../SPEC-021-Transactional-Saga.md) · [Specifications index](README.md).

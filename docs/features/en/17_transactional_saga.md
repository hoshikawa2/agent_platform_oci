# Transactional Saga with compensation

> `agent_framework_oci` feature — English guide.

**Main implementation:** `workflows/models.py`, `workflows/runtime.py`, `workflows/tool_executor.py`, `runtime/agent_runtime.py`.

### 1. What it is and when to use it

Use Saga when a single confirmed business operation requires several independent side effects, such as reserving inventory and charging a payment. Unlike a regular deterministic workflow, a Saga defines compensating operations for previously completed steps. It is not a distributed database transaction. Do not use it for a single read-only lookup or as a replacement for domain-service consistency.

### 2. How it fits into the agent

```text
Routing / intent → parameter collection → confirmation
 → transactional tool policy → WorkflowToolExecutor → versioned Saga
 → MCP steps → success or reverse-order compensation → evidence → response
```

The LLM can extract parameters or compose the answer; the framework owns the workflow sequence, confirmation gate and compensation order. The domain owns the effects, idempotency and compensation semantics. The demo routes `retail_checkout` to `orders_agent`.

### 3. Enable the example

1. Start the retail MCP server and the backend using the existing template instructions. Verify `retail` in `config/mcp_servers.yaml` and enable the catalog tools in `config/tools.yaml`.
2. In the backend's local `.env`, set the following values. Preserve your local endpoints, credentials and model profiles.

```dotenv
ENABLE_TRANSACTIONAL_WORKFLOWS=true
WORKFLOWS_PATH=./workflows
```

3. Merge the following entry under `tool_policies` in `config/tool_policies.yaml` (do not replace the rest of the file).

```yaml
tool_policies:
  concluir_checkout:
    operation_type: transactional
    require_confirmation: true
    requires: [cart_id, amount]
    execution:
      mode: saga
      workflow: checkout_saga
      version: active
```

4. Register the logical operation `concluir_checkout` in the route/catalog and the required `cart_id`, `amount` parameters. `reserve_inventory` and `charge_payment` are transactional; `release_inventory`, `refund_payment` and `validate_checkout` are internal and do not require confirmation. Keep execution-only tools out of intent selection. The runtime validates Saga tool policies before execution.
5. Place the YAML below in `workflows/checkout_saga.v1.yaml`. In `checkout_saga.active.yaml` set `version: 1`.

### 4. Complete workflow definition

This is the shipped demonstration definition, not pseudocode.

```yaml
name: checkout_saga
version: 1
start: reserve
saga:
  enabled: true
  failure_strategy: compensate
nodes:
  - id: reserve
    action: mcp_tool
    side_effect: true
    input:
      tool_name: reserve_inventory
      arguments:
        cart_id: $.input.cart_id
        idempotency_key: $.saga.current_step.idempotency_key
    compensation:
      action: mcp_tool
      retry: 2
      input:
        tool_name: release_inventory
        arguments:
          reservation_id: $.nodes.reserve.result.reservation_id
          idempotency_key: $.saga.current_compensation.idempotency_key
  - id: charge
    action: mcp_tool
    side_effect: true
    input:
      tool_name: charge_payment
      arguments:
        cart_id: $.input.cart_id
        amount: $.input.amount
        idempotency_key: $.saga.current_step.idempotency_key
    compensation:
      action: mcp_tool
      retry: 2
      input:
        tool_name: refund_payment
        arguments:
          payment_id: $.nodes.charge.result.payment_id
          idempotency_key: $.saga.current_compensation.idempotency_key
  - id: validate
    action: mcp_tool
    input:
      tool_name: validate_checkout
      arguments:
        cart_id: $.input.cart_id
        simulate_rejection: $.input.simulate_rejection
edges:
  - from: reserve
    to: charge
  - from: charge
    to: validate
  - from: validate
    to: END
```

### 5. Run happy path and forced failure

Use fresh cart IDs and new test sessions in the demo environment, not production. Submit `Concluir checkout do carrinho TESTE-SAGA-001 no valor de 10` and confirm with `sim` only after the agent asks. Expected: reserve, charge, validate, then `status=COMPLETED` and `saga.status=SUCCEEDED`.

For rollback, use `Concluir checkout do carrinho TESTE-SAGA-002-FORCE-FAIL no valor de 10` and confirm. The demo validation raises an error for the `-FORCE-FAIL` suffix (or `simulate_rejection=true`). Expected: reserve → charge → rejected validation → refund payment → release inventory; overall `FAILED`, Saga `COMPENSATED`. `retry: 2` means up to three compensation attempts, not two.

### 6. Prove the outcome using observability

Locate `IC.TRANSACTIONAL_WORKFLOW_STARTED` and the terminal `IC.TRANSACTIONAL_WORKFLOW_COMPLETED`/`IC.TRANSACTIONAL_WORKFLOW_FAILED` by the same execution ID and trace. Inspect the terminal payload's `saga_status`, `saga_failed_step`, `saga_completed_steps`, `saga_compensation_trace` and `saga_compensation_errors`. A failed workflow may have been fully compensated; it may also have failed before compensation or exhausted a compensation. `FAILED` alone is insufficient evidence. Check MCP results for `refund_payment` (`REFUNDED`) and `release_inventory` (`RELEASED`), and domain records. `ALREADY_ABSENT` is the demo's explicit absent-state result and must be interpreted with domain evidence. On success the Saga uses `SUCCEEDED`, not a separate `COMMITTED` event.

### 7. Failure and production checklist

- Test no confirmation, missing tool/invalid policy, forward-step failure, final validation rejection and an injected compensation failure. Confirm the remaining compensations are attempted even if one fails.
- A failed step that may already have applied a remote effect is not automatically in `completed_steps`. Reconcile ambiguous outcomes by the idempotency key before any retry or manual compensation. Do not blindly resubmit `sim`.
- The demo uses process-local dictionaries and stable hashed IDs; it is not a durable business service. Persist idempotency keys, business state, evidence and checkpoints in production. Define recovery ownership, manual escalation and recovery tests after restart.
- A missing domain action (e.g. `validar_pedido` in the separate return workflow) is an action registry/import problem; it is not a Saga compensation or KBDB error. See [action registration fix](../../../FIX_WORKFLOW_ACTION_REGISTRATION.md).

### 8. Repository references

- [SPEC-021 — Transactional Saga](../../../specs/en/SPEC-021-Transactional-Saga.md) · [Timeouts and resilience](18_timeouts_and_resilience.md) · [Durable idempotency](12_durable_idempotency.md) · [Workflow error recovery](10_workflow_error_recovery.md).
- [Routing](../../../templates/agent_template_backend/config/routing.yaml), [catalog](../../../templates/agent_template_backend/config/tools.yaml), [policy](../../../templates/agent_template_backend/config/tool_policies.yaml), [active version](../../../templates/agent_template_backend/workflows/checkout_saga.active.yaml), [workflow definition](../../../templates/agent_template_backend/workflows/checkout_saga.v1.yaml).
- [MCP demo services](../../../mcp/servers/retail_mcp_server/saga_services.py), [workflow runtime](../../../libs/agent_framework/src/agent_framework/workflows/runtime.py), [policy executor](../../../libs/agent_framework/src/agent_framework/workflows/tool_executor.py), [agent runtime](../../../libs/agent_framework/src/agent_framework/runtime/agent_runtime.py), [workflow model](../../../libs/agent_framework/src/agent_framework/workflows/models.py).
- [English backend workflow](../../../templates/agent_template_backend_en/workflows/checkout_saga.v1.yaml), [deterministic tuning example](../../../Tuning-Performance/Deterministic_Transactional_Workflow/agent_template_backend/workflows/checkout_saga.v1.yaml).
- [Portuguese guide](../pt-BR/17_transactional_saga.md) · [Feature index](README.md).

# Deterministic transactional workflows and Saga

## Purpose

The framework provides a generic executor for multi-step transactions. The LLM remains responsible for interpretation, routing, clarification, and preparing explicit confirmation. After confirmation, critical steps run through a deterministic, versioned workflow.

## Policy

```yaml
tool_policies:
  complete_checkout:
    operation_type: transactional
    require_confirmation: true
    requires: [cart_id, amount]
    execution:
      mode: saga
      workflow: checkout_saga
      version: active
```

`direct_tool` remains the default. `workflow` selects deterministic execution. `saga` selects the same runtime with reverse compensations on failure. `agent` is reserved for explicitly authorized non-deterministic orchestration.

## Built-in MCP action

The framework action `mcp_tool` invokes an MCP tool from workflow YAML. Its `tool_name` must be static; its `arguments` may reference workflow state. A domain-specific Python wrapper is unnecessary when the MCP service already owns the operation.

```yaml
name: checkout_saga
version: 1
start: reserve
saga: {enabled: true, failure_strategy: compensate}
nodes:
  - id: reserve
    action: mcp_tool
    side_effect: true
    input:
      tool_name: reserve_inventory
      arguments: {cart_id: $.input.cart_id, idempotency_key: $.saga.current_step.idempotency_key}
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
      arguments: {cart_id: $.input.cart_id, simulate_rejection: $.input.simulate_rejection}
edges:
  - {from: reserve, to: charge}
  - {from: charge, to: validate}
  - {from: validate, to: END}
```

The logical operation must be `transactional`, require explicit confirmation, and select `execution.mode: saga`. Every side-effecting step must declare a compensation. The executor checks that referenced tools exist in the active MCP catalog. Forward write tools must be `transactional` or `internal`; compensation tools must be `internal` and must not require a second confirmation. Keep internal tools out of user-facing selection keywords.

## Failure and recovery

Retries happen before rollback. The runtime generates deterministic keys at `$.saga.current_step.idempotency_key` and `$.saga.current_compensation.idempotency_key`. Destination services must persist these keys and their outcomes durably. Completed steps are compensated in reverse order. Results expose `FAILED` and a Saga state of `COMPENSATED` or `COMPENSATION_FAILED`, with the failed step, compensation trace, and errors. A failed compensation requires operational reconciliation.

Saga does not provide distributed ACID atomicity and cannot automatically reverse an ambiguous external result. Use a persistent checkpointer, durable idempotent services, authorization, guardrails, and a reconciliation process in production. The retail MCP sample uses in-memory state for demonstration only.

## Versioning

Store `workflows/<name>.vN.yaml` and a `<name>.active.yaml` marker containing the active version. Persist workflow name, version, and execution ID with the transaction record for reproducibility.

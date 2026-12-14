# Timeouts, fallbacks and operational resilience

> `agent_framework_oci` feature — English guide.

**Main implementation:** `config/settings.py`, `analytics/composite_publisher.py`, `analytics/queued_publisher.py`, `analytics/tim_sequence.py`, `a2a/server.py`.

### 1. What it is and when to use it

Limit waiting on external dependencies, isolate slow telemetry sinks and degrade auxiliary services without falsely claiming business success. The current package implements client/handler timeouts, analytics queue/retries/breaker, bounded sequence clients and selected fallbacks. It does not implement a universal timeout policy for every database or a global cross-channel deadline manager.

### 2. Configure existing controls

Merge the following into the local backend `.env` as a reference baseline. These are shipped defaults, not a universal latency SLA. Do not overwrite local credentials, model profiles, DSN or wallet. Existing analytics providers must also be enabled/configured; the queue flag alone does not activate a provider.

```dotenv
# Framework / backend
A2A_TASK_TIMEOUT_SECONDS=120
LLM_TIMEOUT_SECONDS=120
MCP_TOOL_TIMEOUT_SECONDS=30
MCP_GATEWAY_TIMEOUT_SECONDS=60

# Analytics / Observer
ANALYTICS_ASYNC_QUEUE_ENABLED=true
ANALYTICS_QUEUE_CAPACITY=2000
ANALYTICS_QUEUE_SHUTDOWN_TIMEOUT_SECONDS=3
ANALYTICS_SINK_TIMEOUT_SECONDS=2
ANALYTICS_SINK_MAX_ATTEMPTS=2
ANALYTICS_RETRY_BASE_DELAY_SECONDS=0.1
ANALYTICS_RETRY_MAX_DELAY_SECONDS=1
ANALYTICS_CIRCUIT_FAILURE_THRESHOLD=5
ANALYTICS_CIRCUIT_RESET_SECONDS=30
ANALYTICS_FAIL_SILENT=true

# Pub/Sub sequence
PUBSUB_SEQUENCE_PROVIDER=auto
PUBSUB_SEQUENCE_REDIS_CONNECT_TIMEOUT_SECONDS=1
PUBSUB_SEQUENCE_REDIS_SOCKET_TIMEOUT_SECONDS=1
PUBSUB_SEQUENCE_MONGODB_CONNECT_TIMEOUT_MS=2000
PUBSUB_SEQUENCE_MONGODB_SERVER_SELECTION_TIMEOUT_MS=3000
PUBSUB_SEQUENCE_MONGODB_SOCKET_TIMEOUT_MS=3000
PUBSUB_SEQUENCE_MONGODB_WAIT_QUEUE_TIMEOUT_MS=500
PUBSUB_SEQUENCE_MEMORY_FALLBACK=false
```

In the Agent Gateway, review `BACKEND_TIMEOUT_SECONDS` and `A2A_TASK_TIMEOUT_SECONDS`; in Channel Gateway, review `REQUEST_TIMEOUT_SECONDS`. In MCP Gateway, review the per-tool/server `timeout_seconds` and retry settings. LLM profiles can specify `timeout_seconds` in `llm_profiles.yaml` for the OpenAI-compatible path. A client timeout is not necessarily an end-to-end deadline; consider retries, sequential operations and streaming. See the [full settings table](../../../specs/en/SPEC-022-Timeouts-and-Resilience.md#2-configuration).

### 3. How the implementation works

```text
Agent → Observer → bounded queue → worker → independent sinks
                                          ├─ timeout / retry / breaker
                                          └─ healthy sink keeps publishing
```

Queue admission is non-blocking. Each sink is called independently; `ANALYTICS_SINK_TIMEOUT_SECONDS` bounds an attempt through `asyncio.wait_for`, `ANALYTICS_SINK_MAX_ATTEMPTS` limits attempts, and consecutive failures open that sink's breaker. A later call is suppressed until reset, when a probe can resume delivery. The queue may drop events and is not persistent. A successful dispatch counter is not proof that every sink delivered the event. Use durable transaction evidence separately. `shutdown()` attempts to drain on application shutdown; inspect its boolean outcome.

Pub/Sub sequence clients reuse bounded pools. In `auto`, Redis is tried if configured and MongoDB is tried if needed and configured. Memory fallback is opt-in; leave disabled for distributed counters. Sequence may be absent if no backend responds. Moving I/O to a thread does not necessarily stop a remote operation on coroutine cancellation.

### 4. Dependency failure policy

| Failure | Implemented behavior / safe development action |
|---|---|
| Analytics sink slow/unavailable | Queue, limited attempts, breaker; observe drops and sink health. Never substitute telemetry for a financial audit store. |
| Sequence Redis unavailable | `auto` tries configured MongoDB; if none responds, no sequence unless memory fallback is enabled. |
| KBDB connection/retrieval fails | Runtime catches retrieval errors and records technical-error metadata; use remaining authorized evidence only. No dedicated KBDB timeout or breaker is present. |
| Checkpoint transient error | Resilient repository retries; integrity recovery may select previous intact checkpoint. Do not silently create new transactions when state is unknown. |
| LLM timeout/error | Client timeout; summary memory has deterministic fallback. Billing/main generation failures may propagate; no universal fallback provider is implied. |
| MCP timeout | Tool failure or uncertain outcome; gateway may retry per policy. For writes reconcile by idempotency key before retry. |
| A2A handler timeout | Failed task with `Processing timed out`; business success remains unproven. |

### 5. Fault injection and test procedure

Use an isolated test environment and mock services, not real financial operations.

1. Record a successful request with correlation IDs and per-component timing.
2. Inject a slow analytics publisher or make a test sink unavailable; keep a second sink healthy. Use small sink limits in a local test only, e.g. timeout 0.1 s, max attempts 2, breaker threshold 2, reset 1 s. Publish events across the open/reset boundary; inspect `analytics.publisher_failed`, `analytics.circuit.opened`, `analytics.circuit.open` and `health()` counters. Verify the healthy sink continues and no turn waits for queued I/O.
3. In a local test saturate a small queue; inspect `analytics.queue.drop_full`, accepted/dropped counts and shutdown drain result. Validate durable evidence in its own store.
4. Stop test Redis, then test MongoDB, with `PUBSUB_SEQUENCE_PROVIDER=auto`; compare sequence behavior with memory fallback disabled. Restore dependencies and check ordering across replicas.
5. Inject a delayed A2A handler beyond its deadline and check the failed task. For transactional flows use mock side effects and query business state before reissuing any command. Test Saga rollback as described in [Transactional Saga](17_transactional_saga.md).
6. Use a test KBDB connection with a nonworking service; check structured RAG metadata and real duration. Restore the correct service/DSN. The current KBDB path may still wait on driver/network defaults. Driver configuration or a future retrieval deadline must be tested separately.

### 6. Troubleshooting

- `DPY-6001`/`ORA-12514`: verify the database service, DSN and wallet; `DPY-6005` is a connection failure. A 60-second delay is not proof of a configured timeout. Inspect the RAG path and compare with a healthy baseline.
- `404 model not found`: verify endpoint/model compatibility and the effective LLM profile. Do not retry a permanent configuration error as if it were a transient timeout.
- `ImportError: cannot import name shutdown`: confirm `agent_framework.observer.__file__` and source/template alignment; the current observer exports `shutdown`. Do not remove cleanup or overwrite local config to hide a version mismatch.
- An HTTP 200 from `/a2a` may be a successful protocol/polling request, not a successful task. Check final task status and the correlated execution.
- A `FAILED` workflow may be compensated, not compensated, or have an uncertain remote effect. Read Saga fields and durable records; do not infer compensation from timeout alone.

### 7. Repository references

- [SPEC-022 — Timeouts and resilience](../../../specs/en/SPEC-022-Timeouts-and-Resilience.md) · [SPEC-021 — Saga](../../../specs/en/SPEC-021-Transactional-Saga.md) · [Workflow error recovery](10_workflow_error_recovery.md).
- [Backend environment example](../../../templates/agent_template_backend/.env.example), [framework settings](../../../libs/agent_framework/src/agent_framework/config/settings.py), [Agent Gateway settings](../../../apps/agent_gateway/app/settings.py), [Channel Gateway settings](../../../apps/channel_gateway/app/settings.py), [MCP Gateway config](../../../apps/mcp_gateway/config/mcp_gateway.yaml).
- [Analytics factory](../../../libs/agent_framework/src/agent_framework/analytics/factory.py), [queue](../../../libs/agent_framework/src/agent_framework/analytics/queued_publisher.py), [composite](../../../libs/agent_framework/src/agent_framework/analytics/composite_publisher.py), [sequence](../../../libs/agent_framework/src/agent_framework/analytics/tim_sequence.py), [observer](../../../libs/agent_framework/src/agent_framework/observer.py), [KBDB](../../../libs/agent_framework/src/agent_framework/rag/kbdb_service.py).
- Existing related tests: [A2A tasks](../../../tests/test_a2a_async_tasks.py), [checkpoint recovery](../../../tests/unit/test_resilient_checkpointer.py), [Pub/Sub publisher](../../../tests/unit/test_pubsub_analytics_publisher.py), [Observer cross-loop](../../../tests/test_observer_cross_loop_deadlock_fix.py). The fault-injection checklist above is a validation procedure, not a claim that all cases already have automated tests.
- [Portuguese guide](../pt-BR/18_timeouts_and_resilience.md) · [Feature index](README.md).

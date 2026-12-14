# SPEC-022 — Timeouts and Operational Resilience

**Scope:** wait limits, retries, analytics circuit breaker, observability queue, Pub/Sub sequence generation and dependency degradation. Baseline: source distributed in the December 2, 2026 package. This SPEC does not claim a global resilience manager or dedicated KBDB timeout, because these mechanisms are not present in the inspected source.

## 1. Contracts and boundaries

| Component | Implemented mechanism | Outcome / fallback |
|---|---|---|
| A2A | `asyncio.timeout` around the handler | In task mode, `TASK_STATE_FAILED` and `Processing timed out`; cancellation is distinct |
| Agent Gateway / Channel Gateway | HTTP client timeout | Transport error; does not confirm a business outcome. Agent Gateway streaming uses `timeout=None` in that HTTP client path |
| LLM | SDK client timeout and profile | Failures propagate to the caller; Summary Memory has a deterministic fallback; no automatic model switch is implied |
| MCP | Direct or MCP Gateway transport timeout | Call failure; gateway supports retry according to tool/server configuration. Writes require idempotency and reconciliation |
| Analytics / Observer | In-memory queue, per-sink timeout, retries, circuit breaker per instance/sink | Best-effort; isolates publishing from the critical path when the queue is enabled, with no delivery guarantee |
| Pub/Sub sequence | Reused Redis/MongoDB pools with timeouts | `auto`: tries configured Redis then configured MongoDB; local fallback only if enabled; otherwise sequence may be absent |
| Resilient checkpoint | Retry/backoff, integrity envelope, recovery and compaction | May recover an earlier intact checkpoint; not a connection deadline or replacement for durable persistence |
| RAG/KBDB | Retrieval exception handling and failure metadata | Empty context and structured technical error; grounding policies and remaining evidence still apply |

Client timeout, attempt timeout, handler limit and business deadline are different concepts. The A2A limit does not necessarily cancel synchronous I/O already running in a thread or reverse a remote write. Do not simply add configured limits: attempts, sequential calls, backoff, pools, cancellation and streaming affect observed duration.

## 2. Configuration

Framework and gateway settings defaults (explicit units):

| Setting | Default | Scope |
|---|---|---|
| `A2A_TASK_TIMEOUT_SECONDS` | 120 s | A2A handler deadline (backend and Agent Gateway). |
| `BACKEND_TIMEOUT_SECONDS` | 120 s | Agent Gateway HTTP backend client. |
| `REQUEST_TIMEOUT_SECONDS` | 120 s | Channel Gateway client. |
| `LLM_TIMEOUT_SECONDS` | 120 s (runtime); 60 s (Agent Gateway) | Default LLM client timeout; profile `timeout_seconds` can override it in the compatible runtime. |
| `MCP_TOOL_TIMEOUT_SECONDS` | 30 s | Direct MCP client. |
| `MCP_GATEWAY_TIMEOUT_SECONDS` | 60 s | Runtime client for MCP Gateway. |
| `ANALYTICS_SINK_TIMEOUT_SECONDS` | 2 s | Per-attempt publishing limit for each sink. |
| `ANALYTICS_SINK_MAX_ATTEMPTS` | 2 | Total attempts per event/sink. |
| `ANALYTICS_RETRY_BASE_DELAY_SECONDS` / `ANALYTICS_RETRY_MAX_DELAY_SECONDS` | 0.1 / 1 s | Exponential backoff with additional jitter. |
| `ANALYTICS_CIRCUIT_FAILURE_THRESHOLD` | 5 | Consecutive failures per sink (counted per attempt). |
| `ANALYTICS_CIRCUIT_RESET_SECONDS` | 30 s | Open window before allowing a probe. |
| `ANALYTICS_ASYNC_QUEUE_ENABLED` / `ANALYTICS_QUEUE_CAPACITY` | true / 2000 | Bounded, non-blocking in-memory queue. |
| `ANALYTICS_QUEUE_SHUTDOWN_TIMEOUT_SECONDS` | 3 s | Configured worker drain/stop limit. |
| `ANALYTICS_FAIL_SILENT` | true | Composite failures are not propagated to the caller by default. |
| `GCP_PUBSUB_TIMEOUT_SECONDS` | 30 s | Pub/Sub future timeout; factory caps at min(provider, 0.8 × sink timeout). |
| `PUBSUB_SEQUENCE_REDIS_CONNECT_TIMEOUT_SECONDS` / `PUBSUB_SEQUENCE_REDIS_SOCKET_TIMEOUT_SECONDS` | 1 / 1 s | Redis sequence connection and socket. |
| `PUBSUB_SEQUENCE_MONGODB_CONNECT_TIMEOUT_MS` / `PUBSUB_SEQUENCE_MONGODB_SERVER_SELECTION_TIMEOUT_MS` | 2000 / 3000 ms | MongoDB connection and server selection. |
| `PUBSUB_SEQUENCE_MONGODB_SOCKET_TIMEOUT_MS` / `PUBSUB_SEQUENCE_MONGODB_WAIT_QUEUE_TIMEOUT_MS` | 3000 / 500 ms | MongoDB socket and pool wait. |
| `PUBSUB_SEQUENCE_REDIS_MAX_CONNECTIONS` / `PUBSUB_SEQUENCE_MONGODB_MAX_POOL_SIZE` | 10 / 10 | Sequence pool connection limits. |
| `PUBSUB_SEQUENCE_MEMORY_FALLBACK` | false | Optional local fallback; not global across replicas. |
| `CHECKPOINT_RETRY_MAX_ATTEMPTS` | 3 | Resilient repository attempts. |
| `CHECKPOINT_RETRY_BASE_DELAY_SECONDS` / `CHECKPOINT_RETRY_MAX_DELAY_SECONDS` / `CHECKPOINT_RETRY_JITTER_SECONDS` | 0.05 / 1 / 0.05 s | Checkpoint backoff and jitter, not an operation deadline. |


In `apps/mcp_gateway/config/mcp_gateway.yaml`, configure `timeout_seconds` and `retry: {enabled, max_attempts, backoff_ms}` at the appropriate scope; discovery has its own timeout (10 s in the example). Avoid automatic write retries without idempotency; HTTP retry code cannot prove whether a side effect occurred. `PUBSUB_SEQUENCE_PROVIDER` accepts `auto`, `redis`, `mongodb` (or `mongo`), `memory`, `none`.

## 3. Resilient observability flow

```text
Event → Observer/EventBus → QueuedAnalyticsPublisher (optional)
      → worker → CompositeAnalyticsPublisher
                 ├─ sink A: timeout → retry → circuit breaker
                 └─ sink B: independent parallel execution
```

`CompositeAnalyticsPublisher` sends to sinks in parallel. Attempt failures accumulate up to the threshold; subsequent calls are suppressed during the open window. After reset, the code permits a probe and success clears the counter. Retries within an already started call may continue. The queue uses `put_nowait`, drops when full or closed, and is not a durable outbox. `shutdown()` attempts draining and returns a boolean; treat `False` as incomplete drain. The configured shutdown limit is not a guarantee that external I/O uncooperative with cancellation has terminated.

## 4. Operational evidence

| Source | Implemented logs / fields |
|---|---|
| Analytics composite | `analytics.publisher_failed`, `analytics.circuit.opened`, `analytics.circuit.open`; per-sink `health()`: `state`, `consecutive_failures`, `published_total`, `suppressed_total` |
| Analytics queue | `analytics.queue.drop_full`, `analytics.queue.drop_closed`, `analytics.queue.dispatch_failed`, `analytics.queue.shutdown_drain_timeout`; `health()`: depth, capacity, accepted, dropped, completed/failed dispatch, worker and sinks |
| Sequence | `tim_sequence.redis_failed`, `tim_sequence.mongodb_failed`, `tim_sequence.mongodb_ttl_index_failed`; check sequence presence/order |
| Checkpoint | `checkpoint.<op>.retry` and recovery logs; correlate with thread/checkpoint |
| RAG | `rag.retrieve.completed` on success; `attempted`, `failed`, `technical_error`, `technical_error_in_rag`, `status`, `error`, `provider`, `namespace`, `required_by_tool` metadata on failure |
| Runtime/A2A | Failure spans, `workflow.failed`, `NOC.005` when emitted by runtime, failed A2A task |

Queue acceptance is not delivery proof; `dispatch_completed_total` may include silent composite failures or suppressed sinks. Inspect per-sink health and destination evidence. Correlate `request_id`, `trace_id`, `session_id`, `message_id`, `agent_id`; avoid logging secrets or unnecessary PII.

## 5. Limits and operational safety policy

- `KBDBService._connect()` uses DSN/wallet and `oracledb.connect` without an explicit timeout in that function; `retrieve` uses `asyncio.to_thread`. No `KBDB_TIMEOUT_SECONDS` setting or KBDB breaker is demonstrated in this package. Driver/DSN adjustments and a dedicated retrieval deadline are improvements to validate, not existing flags.
- `SKIP_RAG_WHEN_MCP_SUFFICIENT=true` allows skipping retrieval when MCP explicitly declares sufficiency and policy permits. RAG failure does not authorize fabricated content; respect `KBDB_GROUNDED_ONLY` and evidence requirements.
- Do not indiscriminately fail open for identity, authorization, confirmation, idempotency, checkpoints or business evidence. Do not use the analytics queue as the only transaction audit source.
- Coordinated global deadlines across channels, cross-cutting breakers for Oracle/KBDB/cache/memory, bulkheads and durable transaction fallback are additional requirements, not proven features of this baseline.
- For Saga, a timeout after dispatch is potentially an unknown outcome: query the service by idempotency key, reconcile effects, then decide on retry/compensation. See [SPEC-021](SPEC-021-Transactional-Saga.md).

## 6. Acceptance criteria / fault injection

1. Slow sink and healthy sink: bounded attempt, healthy sink continues, queue accepts without waiting for I/O; observe retries, breaker opening and reset.
2. Full queue: observable drop without blocking the turn; durable evidence remains in its own store.
3. Redis unavailable in `auto`: configured MongoDB is tried; disabled memory fallback does not fabricate a local sequence. Validate multi-replica behavior.
4. A2A handler exceeds deadline: task fails with timeout message; no write-success claim. Validate cancellation and reconciliation separately.
5. KBDB unavailable: error metadata and no retrieved context; measure real latency without assuming a 2 s or 120 s connection limit.
6. MCP/LLM unavailable: exercise client limits, configured retry and safe response, without duplicate effects; simulate recovery.
7. Shutdown with slow sink: inspect drain result, logs and acceptable loss only for best-effort telemetry.

## 7. References

- [Practical guide](../../docs/features/en/18_timeouts_and_resilience.md) · [SPEC-020 — SRE](SPEC-020-Operational-Readiness-and-SRE-Model.md) · [SPEC-007 — Observability](SPEC-007-Observability.md).
- [Settings](../../libs/agent_framework/src/agent_framework/config/settings.py), [factory](../../libs/agent_framework/src/agent_framework/analytics/factory.py), [composite](../../libs/agent_framework/src/agent_framework/analytics/composite_publisher.py), [queue](../../libs/agent_framework/src/agent_framework/analytics/queued_publisher.py), [sequence](../../libs/agent_framework/src/agent_framework/analytics/tim_sequence.py), [Observer](../../libs/agent_framework/src/agent_framework/observer.py).
- [A2A](../../libs/agent_framework/src/agent_framework/a2a/server.py), [LLM](../../libs/agent_framework/src/agent_framework/llm/providers.py), [MCP client](../../libs/agent_framework/src/agent_framework/mcp/client.py), [checkpoint](../../libs/agent_framework/src/agent_framework/checkpoints/checkpoint_repository.py), [KBDB](../../libs/agent_framework/src/agent_framework/rag/kbdb_service.py), [runtime](../../libs/agent_framework/src/agent_framework/runtime/agent_runtime.py).
- [Portuguese version](../SPEC-022-Timeouts-and-Resilience.md) · [Specifications index](README.md).

# SPEC-022 — Timeouts e Resiliência Operacional

**Escopo:** limites de espera, retry, circuit breaker de analytics, fila de observabilidade, sequência Pub/Sub e degradação de dependências. Baseline: código distribuído no pacote de 02/12/2026. Esta SPEC não declara um gerenciador global de resiliência nem um timeout dedicado para KBDB, pois esses mecanismos não estão presentes no código-fonte inspecionado.

## 1. Contratos e fronteiras

| Componente | Mecanismo implementado | Resultado / fallback |
|---|---|---|
| A2A | `asyncio.timeout` envolvendo o handler | Em task mode, `TASK_STATE_FAILED` e `Processing timed out`; cancelamento é estado distinto |
| Agent Gateway / Channel Gateway | Timeout do cliente HTTP | Erro de transporte; não confirma resultado de negócio. Streaming do Agent Gateway usa `timeout=None` no cliente HTTP desse caminho |
| LLM | Timeout no cliente SDK e profile | Falhas propagadas ao chamador; Summary Memory possui fallback determinístico; não implica troca automática de modelo |
| MCP | Timeout do transporte direto ou via MCP Gateway | Falha da chamada; gateway permite retry conforme configuração da tool/servidor. Operações de escrita exigem idempotência e reconciliação |
| Analytics / Observer | Fila em memória, timeout por sink, retry, circuit breaker por instância/sink | Best-effort; isola a publicação do caminho crítico quando a fila está ativa, sem garantia de entrega |
| Sequência Pub/Sub | Pools reutilizados Redis/MongoDB com timeouts | `auto`: tenta Redis configurado, depois MongoDB configurado; fallback local somente se habilitado; caso contrário pode não retornar sequência |
| Checkpoint resiliente | Retry/backoff, envelope de integridade, recuperação e compactação | Pode recuperar checkpoint anterior íntegro; não representa timeout de conexão nem substitui persistência durável |
| RAG/KBDB | Captura de exceções de retrieval e metadata de falha | Contexto vazio e erro técnico estruturado; política de grounding e evidências restantes continuam relevantes |

Timeout de cliente, timeout de tentativa, limite de handler e deadline de negócio são conceitos diferentes. O limite A2A não cancela necessariamente I/O síncrono já iniciado em uma thread nem desfaz uma escrita remota. Não somar mecanicamente os limites: tentativas, chamadas sequenciais, backoff, pools, cancelamento e streaming podem alterar o tempo observado.

## 2. Configuração

Valores padrão do `Settings` do framework e dos settings dos gateways (unidades explícitas):

| Configuração | Padrão | Escopo |
|---|---|---|
| `A2A_TASK_TIMEOUT_SECONDS` | 120 s | Prazo do handler A2A (backend e Agent Gateway). |
| `BACKEND_TIMEOUT_SECONDS` | 120 s | Cliente do Agent Gateway para backend HTTP. |
| `REQUEST_TIMEOUT_SECONDS` | 120 s | Cliente do Channel Gateway. |
| `LLM_TIMEOUT_SECONDS` | 120 s (runtime); 60 s (Agent Gateway) | Timeout padrão do cliente LLM; `timeout_seconds` em profile pode sobrescrever no runtime compatível. |
| `MCP_TOOL_TIMEOUT_SECONDS` | 30 s | Cliente MCP direto. |
| `MCP_GATEWAY_TIMEOUT_SECONDS` | 60 s | Cliente do runtime para MCP Gateway. |
| `ANALYTICS_SINK_TIMEOUT_SECONDS` | 2 s | Limite por tentativa de publicação em cada sink. |
| `ANALYTICS_SINK_MAX_ATTEMPTS` | 2 | Total de tentativas por evento/sink. |
| `ANALYTICS_RETRY_BASE_DELAY_SECONDS` / `ANALYTICS_RETRY_MAX_DELAY_SECONDS` | 0.1 / 1 s | Backoff exponencial com jitter adicional. |
| `ANALYTICS_CIRCUIT_FAILURE_THRESHOLD` | 5 | Falhas consecutivas por sink (contadas por tentativa). |
| `ANALYTICS_CIRCUIT_RESET_SECONDS` | 30 s | Janela aberta antes de permitir sondagem. |
| `ANALYTICS_ASYNC_QUEUE_ENABLED` / `ANALYTICS_QUEUE_CAPACITY` | true / 2000 | Fila em memória, limitada e não bloqueante. |
| `ANALYTICS_QUEUE_SHUTDOWN_TIMEOUT_SECONDS` | 3 s | Limite configurado para drenar/parar o worker. |
| `ANALYTICS_FAIL_SILENT` | true | Falhas do composite não são propagadas ao chamador por padrão. |
| `GCP_PUBSUB_TIMEOUT_SECONDS` | 30 s | Limite do future Pub/Sub; factory restringe a min(provider, 0.8 × sink timeout). |
| `PUBSUB_SEQUENCE_REDIS_CONNECT_TIMEOUT_SECONDS` / `PUBSUB_SEQUENCE_REDIS_SOCKET_TIMEOUT_SECONDS` | 1 / 1 s | Conexão e socket da sequência Redis. |
| `PUBSUB_SEQUENCE_MONGODB_CONNECT_TIMEOUT_MS` / `PUBSUB_SEQUENCE_MONGODB_SERVER_SELECTION_TIMEOUT_MS` | 2000 / 3000 ms | Conexão e seleção do servidor MongoDB. |
| `PUBSUB_SEQUENCE_MONGODB_SOCKET_TIMEOUT_MS` / `PUBSUB_SEQUENCE_MONGODB_WAIT_QUEUE_TIMEOUT_MS` | 3000 / 500 ms | Socket e espera no pool MongoDB. |
| `PUBSUB_SEQUENCE_REDIS_MAX_CONNECTIONS` / `PUBSUB_SEQUENCE_MONGODB_MAX_POOL_SIZE` | 10 / 10 | Limites de conexões do pool de sequência. |
| `PUBSUB_SEQUENCE_MEMORY_FALLBACK` | false | Fallback local opcional; não é global entre réplicas. |
| `CHECKPOINT_RETRY_MAX_ATTEMPTS` | 3 | Tentativas do repositório resiliente. |
| `CHECKPOINT_RETRY_BASE_DELAY_SECONDS` / `CHECKPOINT_RETRY_MAX_DELAY_SECONDS` / `CHECKPOINT_RETRY_JITTER_SECONDS` | 0.05 / 1 / 0.05 s | Backoff e jitter do checkpoint, não prazo total da operação. |


Em `apps/mcp_gateway/config/mcp_gateway.yaml`, configure `timeout_seconds` e `retry: {enabled, max_attempts, backoff_ms}` no escopo apropriado; descoberta possui timeout próprio (10 s no exemplo). Evite retries automáticos de escrita sem idempotência; o código de retry HTTP não prova se um efeito foi aplicado. `PUBSUB_SEQUENCE_PROVIDER` aceita `auto`, `redis`, `mongodb` (ou `mongo`), `memory`, `none`.

## 3. Fluxo da observabilidade resiliente

```text
Evento → Observer/EventBus → QueuedAnalyticsPublisher (opcional)
       → worker → CompositeAnalyticsPublisher
                  ├─ sink A: timeout → retry → circuit breaker
                  └─ sink B: execução independente em paralelo
```

`CompositeAnalyticsPublisher` envia aos sinks em paralelo. Falhas por tentativa acumulam até o threshold; chamadas posteriores são suprimidas durante a janela aberta. Após reset, o código permite sondagem e um sucesso limpa o contador. Retries da chamada já iniciada podem continuar. A fila usa `put_nowait`, descarta em saturação ou fechamento e não é outbox durável. `shutdown()` tenta drenar e retorna booleano; tratar `False` como drenagem incompleta. O limite configurado de shutdown não é garantia de término de I/O externo que não coopere com cancelamento.

## 4. Evidências operacionais

| Origem | Logs / campos implementados |
|---|---|
| Analytics composite | `analytics.publisher_failed`, `analytics.circuit.opened`, `analytics.circuit.open`; `health()` por sink: `state`, `consecutive_failures`, `published_total`, `suppressed_total` |
| Analytics queue | `analytics.queue.drop_full`, `analytics.queue.drop_closed`, `analytics.queue.dispatch_failed`, `analytics.queue.shutdown_drain_timeout`; `health()`: profundidade, capacidade, aceitos, descartados, dispatch concluído/falho, worker e sinks |
| Sequência | `tim_sequence.redis_failed`, `tim_sequence.mongodb_failed`, `tim_sequence.mongodb_ttl_index_failed`; verificar presença/ordenação da sequência |
| Checkpoint | `checkpoint.<op>.retry` e logs de recuperação; correlacionar com thread/checkpoint |
| RAG | `rag.retrieve.completed` quando bem-sucedido; metadata `attempted`, `failed`, `technical_error`, `technical_error_in_rag`, `status`, `error`, `provider`, `namespace`, `required_by_tool` na falha |
| Runtime/A2A | spans de falha, `workflow.failed`, `NOC.005` quando emitido pelo runtime, task failed no A2A |

A aceitação de um evento pela fila não prova entrega; `dispatch_completed_total` também pode incluir falhas silenciosas do composite ou sinks suprimidos. Verificar saúde por sink e evidência no destino. Correlacionar `request_id`, `trace_id`, `session_id`, `message_id`, `agent_id`; não registrar segredos ou PII desnecessária.

## 5. Limites e política de segurança operacional

- `KBDBService._connect()` usa DSN/wallet e `oracledb.connect` sem timeout explícito nessa função; `retrieve` usa `asyncio.to_thread`. Não há configuração `KBDB_TIMEOUT_SECONDS` nem circuit breaker KBDB comprovados neste pacote. Ajustes do driver/DSN e prazo de retrieval dedicado são melhorias a validar, não flags existentes.
- `SKIP_RAG_WHEN_MCP_SUFFICIENT=true` permite evitar retrieval quando MCP declara suficiência e a política permite. Falha de RAG não autoriza inventar conteúdo; respeitar `KBDB_GROUNDED_ONLY` e requisitos de evidência.
- Não aplicar fail-open indiscriminado a identidade, autorização, confirmação, idempotência, checkpoint ou evidências de negócio. Não usar fila de analytics como única fonte de auditoria de transações.
- Deadline global coordenado em todos os canais, circuit breaker transversal para Oracle/KBDB/cache/memória, bulkheads e fallback durável para transações são requisitos adicionais, não funcionalidades comprovadas por esta baseline.
- Para Saga, timeout após envio significa resultado potencialmente desconhecido: consultar o serviço por chave de idempotência, reconciliar efeitos e só então decidir retry/compensação. Ver [SPEC-021](SPEC-021-Transactional-Saga.md).

## 6. Critérios de aceite / fault injection

1. Sink lento e outro saudável: tentativa limitada, sink saudável continua, fila aceita sem esperar o I/O; observar retry, abertura e reset.
2. Fila cheia: descarte observável, sem bloquear atendimento; evidências duráveis continuam em armazenamento próprio.
3. Redis indisponível em `auto`: MongoDB configurado é tentado; memória desabilitada não fabrica sequência local. Validar comportamento multi-réplica.
4. Handler A2A excede prazo: task falha com mensagem de timeout; não confirmar execução de escrita. Validar cancelamento e reconciliação separadamente.
5. KBDB indisponível: metadata de erro e ausência de contexto recuperado; medir latência real, sem pressupor limite de 2 s ou 120 s para a conexão.
6. MCP/LLM indisponível: testar limites do cliente, retry configurado e resposta segura, sem duplicar efeitos; simular recuperação.
7. Shutdown com sink lento: verificar retorno da drenagem, logs e perda aceitável apenas para telemetria best-effort.

## 7. Referências

- [Guia prático](../docs/features/pt-BR/18_timeouts_and_resilience.md) · [SPEC-020 — SRE](SPEC-020-Operational-Readiness-and-SRE-Model.md) · [SPEC-007 — Observabilidade](SPEC-007-Observability.md).
- [Settings](../libs/agent_framework/src/agent_framework/config/settings.py), [factory](../libs/agent_framework/src/agent_framework/analytics/factory.py), [composite](../libs/agent_framework/src/agent_framework/analytics/composite_publisher.py), [queue](../libs/agent_framework/src/agent_framework/analytics/queued_publisher.py), [sequência](../libs/agent_framework/src/agent_framework/analytics/tim_sequence.py), [Observer](../libs/agent_framework/src/agent_framework/observer.py).
- [A2A](../libs/agent_framework/src/agent_framework/a2a/server.py), [LLM](../libs/agent_framework/src/agent_framework/llm/providers.py), [MCP client](../libs/agent_framework/src/agent_framework/mcp/client.py), [checkpoint](../libs/agent_framework/src/agent_framework/checkpoints/checkpoint_repository.py), [KBDB](../libs/agent_framework/src/agent_framework/rag/kbdb_service.py), [runtime](../libs/agent_framework/src/agent_framework/runtime/agent_runtime.py).
- [English version](en/SPEC-022-Timeouts-and-Resilience.md) · [Índice de SPECs](README.md).

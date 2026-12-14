# Timeouts, fallbacks e resiliência operacional

> Feature do `agent_framework_oci` — guia em português.

**Implementação principal:** `config/settings.py`, `analytics/composite_publisher.py`, `analytics/queued_publisher.py`, `analytics/tim_sequence.py`, `a2a/server.py`.

### 1. O que é e quando usar

Limitar espera por dependências externas, isolar destinos de telemetria lentos e degradar serviços auxiliares sem declarar falsamente sucesso de negócio. O pacote atual implementa timeouts de clientes/handler, fila/retry/circuit breaker de analytics, clientes de sequência limitados e fallbacks específicos. Não implementa uma política universal de timeout para todos os bancos nem um gerenciador de deadline global para todos os canais.

### 2. Como configurar os controles existentes

Mescle os valores abaixo no `.env` local do backend como baseline de referência. São os defaults distribuídos, não um SLA universal de latência. Preserve credenciais, perfis LLM, DSN e wallet. Os providers de analytics também precisam estar habilitados/configurados; somente a flag da fila não ativa um provider.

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

No Agent Gateway, revise `BACKEND_TIMEOUT_SECONDS` e `A2A_TASK_TIMEOUT_SECONDS`; no Channel Gateway, `REQUEST_TIMEOUT_SECONDS`. No MCP Gateway, revise `timeout_seconds` e retry por tool/servidor. Perfis LLM podem especificar `timeout_seconds` em `llm_profiles.yaml` no caminho OpenAI-compatible. Timeout de cliente não é necessariamente deadline ponta a ponta; considere tentativas, chamadas sequenciais e streaming. Consulte a [tabela completa](../../../specs/SPEC-022-Timeouts-and-Resilience.md#2-configuração).

### 3. Como funciona internamente

```text
Agente → Observer → fila limitada → worker → sinks independentes
                                           ├─ timeout / retry / breaker
                                           └─ sink saudável continua publicando
```

A admissão na fila é não bloqueante. Cada sink é chamado independentemente; `ANALYTICS_SINK_TIMEOUT_SECONDS` limita uma tentativa via `asyncio.wait_for`, `ANALYTICS_SINK_MAX_ATTEMPTS` limita tentativas e falhas consecutivas abrem o breaker daquele sink. Chamadas posteriores são suprimidas até o reset, quando uma sondagem pode retomar a publicação. A fila pode descartar eventos e não é persistente. Contador de dispatch concluído não prova entrega de todos os sinks. Use evidência transacional durável separadamente. `shutdown()` tenta drenar no encerramento da aplicação; inspecione seu retorno booleano.

Os clientes de sequência Pub/Sub reutilizam pools limitados. Em `auto`, Redis é tentado se configurado; MongoDB é tentado se necessário e configurado. Fallback em memória é opt-in; mantenha desativado em contadores distribuídos. A sequência pode ficar ausente se nenhum backend responder. Mover I/O para thread não garante interromper operação remota ao cancelar a corrotina.

### 4. Política de falha por dependência

| Falha | Comportamento implementado / ação segura de desenvolvimento |
|---|---|
| Sink de analytics lento/indisponível | Fila, tentativas limitadas, breaker; observar descartes e saúde por sink. Nunca substituir auditoria financeira por telemetria. |
| Redis de sequência indisponível | `auto` tenta MongoDB configurado; se nenhum responder, sem sequência salvo fallback de memória habilitado. |
| Conexão/retrieval KBDB falha | Runtime captura erro e registra metadata técnica; usar somente evidências restantes autorizadas. Não há timeout ou breaker específico de KBDB. |
| Erro transitório no checkpoint | Repositório resiliente tenta novamente; recuperação por integridade pode selecionar checkpoint anterior. Não criar nova transação silenciosamente se o estado é desconhecido. |
| LLM timeout/erro | Timeout de cliente; summary memory possui fallback determinístico. Falhas da geração principal/Billing podem propagar; não há fallback universal de provider implícito. |
| MCP timeout | Falha de chamada ou resultado incerto; gateway pode tentar novamente conforme policy. Para escrita, reconciliar pela chave de idempotência antes de retry. |
| Handler A2A excede timeout | Task falha com `Processing timed out`; sucesso de negócio não comprovado. |

### 5. Injeção de falhas e roteiro de teste

Use ambiente isolado de teste e serviços mock, não operações financeiras reais.

1. Registre uma execução bem-sucedida com IDs de correlação e tempos por componente.
2. Injete um publisher lento ou indisponibilize um sink de teste; mantenha outro saudável. Use limites pequenos somente no teste local, por exemplo timeout 0,1 s, máximo 2 tentativas, threshold 2, reset 1 s. Publique eventos antes/durante/após a abertura; inspecione `analytics.publisher_failed`, `analytics.circuit.opened`, `analytics.circuit.open` e contadores de `health()`. Verifique que o sink saudável continua e o turno não aguarda I/O da fila.
3. Sature uma fila pequena em teste local; examine `analytics.queue.drop_full`, aceitos/descartados e resultado da drenagem. Valide evidências duráveis em seu armazenamento próprio.
4. Pare Redis e depois MongoDB de teste com `PUBSUB_SEQUENCE_PROVIDER=auto`; compare comportamento de sequência com fallback de memória desabilitado. Restaure e valide ordenação entre réplicas.
5. Injete atraso no handler A2A além do prazo e confirme task failed. Em transações, use efeitos mock e consulte estado de negócio antes de repetir qualquer comando. Teste rollback pelo [guia Saga](17_transactional_saga.md).
6. Use conexão KBDB de teste com serviço indisponível; verifique metadata estruturada e duração real. Restaure serviço/DSN correto. O caminho atual pode aguardar defaults de driver/rede; ajuste do driver ou futuro deadline de retrieval deve ser testado separadamente.

### 6. Troubleshooting

- `DPY-6001`/`ORA-12514`: verifique serviço de banco, DSN e wallet; `DPY-6005` é erro de conexão. Uma demora de 60 s não comprova timeout configurado. Inspecione o RAG e compare com baseline saudável.
- `404 model not found`: verifique compatibilidade endpoint/modelo e profile efetivo. Não repita erro permanente de configuração como se fosse timeout transitório.
- `ImportError: cannot import name shutdown`: confirme `agent_framework.observer.__file__` e alinhamento fonte/template; o observer atual exporta `shutdown`. Não remova cleanup nem sobrescreva configuração local para esconder incompatibilidade de versão.
- HTTP 200 em `/a2a` pode significar sucesso do protocolo/polling, não da tarefa. Confira status final e execução correlacionada.
- Workflow `FAILED` pode ter sido compensado, não compensado ou ter efeito remoto incerto. Leia campos Saga e registros duráveis; não deduza compensação apenas pelo timeout.

### 7. Referências no repositório

- [SPEC-022 — Timeout e resiliência](../../../specs/SPEC-022-Timeouts-and-Resilience.md) · [SPEC-021 — Saga](../../../specs/SPEC-021-Transactional-Saga.md) · [Recuperação de erro](10_workflow_error_recovery.md).
- [Exemplo de ambiente backend](../../../templates/agent_template_backend/.env.example), [settings do framework](../../../libs/agent_framework/src/agent_framework/config/settings.py), [settings do Agent Gateway](../../../apps/agent_gateway/app/settings.py), [settings do Channel Gateway](../../../apps/channel_gateway/app/settings.py), [config MCP Gateway](../../../apps/mcp_gateway/config/mcp_gateway.yaml).
- [Factory analytics](../../../libs/agent_framework/src/agent_framework/analytics/factory.py), [fila](../../../libs/agent_framework/src/agent_framework/analytics/queued_publisher.py), [composite](../../../libs/agent_framework/src/agent_framework/analytics/composite_publisher.py), [sequência](../../../libs/agent_framework/src/agent_framework/analytics/tim_sequence.py), [observer](../../../libs/agent_framework/src/agent_framework/observer.py), [KBDB](../../../libs/agent_framework/src/agent_framework/rag/kbdb_service.py).
- Testes existentes relacionados: [tarefas A2A](../../../tests/test_a2a_async_tasks.py), [recuperação de checkpoint](../../../tests/unit/test_resilient_checkpointer.py), [publisher Pub/Sub](../../../tests/unit/test_pubsub_analytics_publisher.py), [Observer cross-loop](../../../tests/test_observer_cross_loop_deadlock_fix.py). O roteiro de injeção de falhas acima é procedimento de validação, não afirmação de cobertura automatizada de todos os casos.
- [English guide](../en/18_timeouts_and_resilience.md) · [Índice de features](README.md).

# SPEC-024 — Modo dinâmico de execução cognitiva

**Status:** implementada como opção experimental do framework e do template de referência

**Escopo:** `CognitiveRouter`, `CognitiveCompiler`, `CognitiveCompiledExecution`,
`CognitiveEnterpriseRouter`, `AgentWorkflow` e o template
`Tuning-Performance/Cognitive_Router_Dynamic`.

## 1. Objetivo

Adicionar uma modalidade opcional de automação ao Cognitive Router sem alterar
o comportamento dos agentes legados nem transformar o planejamento cognitivo em
autorização de negócio.

O framework passa a suportar dois modos explícitos:

| Modo | Comportamento | Uso recomendado |
|---|---|---|
| `bounded` | Produz `CognitivePlan` e deixa a aplicação executar a topologia por componentes conhecidos. | Produção enterprise, transações e agentes de risco alto. |
| `dynamic` | Compila o plano em um executor registrado, com limites de paralelismo e iteração. | Pesquisa, comparação, diagnóstico e composição exploratória. |

O padrão é `bounded`.

## 2. Princípios de segurança

O modo dinâmico é uma automação controlada, não um gerador arbitrário de
agentes. O compilador:

1. seleciona somente builders registrados pela aplicação;
2. não cria agentes, tools ou permissões a partir da mensagem;
3. não substitui confirmação, políticas MCP, guardrails ou Saga;
4. aplica limites explícitos de paralelismo e iteração;
5. retorna `bounded_fallback` quando não encontra executor registrado;
6. registra a execução compilada para depuração e auditoria.

## 3. Arquitetura

```text
Gateway
  → EnterpriseRouter
  → CognitiveRouter(execution_mode)
  → CognitivePlan
  → CognitiveCompiler (somente no modo dynamic)
  → builder registrado
  → AgentWorkflow / Supervisor / Workflow
  → runtime transacional, MCP e observabilidade
```

O `EnterpriseRouter` continua responsável por agente, intent, estado,
continuidade, parâmetros, multi-intent e precedência transacional.

## 4. Contratos

### 4.1 `CognitiveCompiler`

```python
class CognitiveCompiler:
    def __init__(
        self,
        builders: Mapping[str, tuple[str, int, int]] | None = None,
    ): ...

    def compile(
        self,
        plan: CognitivePlan,
        decision: RouteDecision,
    ) -> CognitiveCompiledExecution: ...
```

O mapa de builders usa:

```text
protocol_id → (entrypoint, max_parallel, max_iterations)
```

### 4.2 `CognitiveCompiledExecution`

```python
@dataclass(frozen=True)
class CognitiveCompiledExecution:
    protocol_id: str
    entrypoint: str
    route: str | None
    max_parallel: int = 1
    max_iterations: int = 1
    transactional: bool = False
```

O objeto é serializado em `RouteDecision.metadata["cognitive"]["compiled_execution"]`.

### 4.3 Configuração da classe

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

Valores aceitos para `execution_mode`: `bounded` e `dynamic`. Qualquer outro
valor deve falhar na inicialização.

## 5. Builders padrão

O framework fornece os seguintes bindings demonstrativos:

| Protocolo | Entrypoint | Paralelismo | Iterações |
|---|---|---:|---:|
| `direct_response` | `agent` | 1 | 1 |
| `specialist_fanout` | `supervisor_agent` | 4 | 1 |
| `debate` | `supervisor_agent` | 4 | 2 |
| `loop_validation` | `supervisor_agent` | 1 | 3 |
| `transactional_workflow` | `workflow` | 1 | 1 |
| `approval_gated_execution` | `workflow` | 1 | 1 |

Esses bindings não dispensam a implementação do nó executor. Eles apenas
associam o plano ao entrypoint que já existe no workflow.

## 6. Precedência e transações

O modo dinâmico não pode assumir um turno que pertence a workflow pausado,
coleta de parâmetros, confirmação, abandono, intent shift ou continuidade.

Para operações transacionais:

```text
CognitiveCompiler escolhe o entrypoint workflow
  → Transaction Runtime valida parâmetros e policy
  → confirmação explícita
  → MCP / Saga / compensação / circuit breaker
```

`approval_required` e `transactional=true` são metadados de planejamento. O
runtime deve continuar exigindo consentimento e autorização próprios.

## 7. Compatibilidade e versionamento

- `EnterpriseRouter` sem `CognitiveRouter` permanece compatível.
- `CognitiveRouter(execution_mode="bounded")` preserva o contrato anterior.
- O modo `dynamic` deve ser habilitado explicitamente no código da variante.
- Mudanças nos builders devem ser versionadas junto com o workflow que os executa.
- Um agente enterprise de risco alto deve permanecer em `bounded` até possuir
  testes de regressão, limites, observabilidade e aprovação operacional.

## 8. Observabilidade e métricas

Além do evento `router.cognitive.plan`, o modo dinâmico deve expor:

- `execution_mode`;
- `compiled_execution.entrypoint`;
- protocolo compilado;
- limites de paralelismo e iteração;
- fallback do compilador;
- duração e resultado do executor;
- correlação de sessão, tenant, agente e intent.

Métricas mínimas: `cognitive.dynamic.compile.total`,
`cognitive.dynamic.fallback.total`, `cognitive.dynamic.execution.total`,
`cognitive.dynamic.execution.error` e `cognitive.dynamic.iterations`.

## 9. Testes e critérios de aceite

1. O modo padrão é `bounded`.
2. O modo `bounded` não produz `compiled_execution`.
3. O modo `dynamic` compila apenas protocolos com builder registrado.
4. Builder ausente produz `bounded_fallback` ou erro controlado, nunca execução arbitrária.
5. Fan-out respeita `max_parallel`.
6. Loop respeita `max_iterations`.
7. Transação dinâmica continua exigindo confirmação.
8. Agente e intent continuam sendo definidos pelo EnterpriseRouter.
9. Falha do LLM semântico não altera o executor seguro.
10. Agentes legados continuam passando sem a nova classe.

## 10. Template de referência

O exemplo executável está em
`Tuning-Performance/Cognitive_Router_Dynamic/agent_template_backend`.
O README da variante documenta instalação, implementação, builders,
testes HTTP, fallback e critérios para decidir entre `bounded` e `dynamic`.

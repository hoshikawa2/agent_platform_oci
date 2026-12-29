# Cognitive Router — guia de desenvolvimento

## Objetivo

O Cognitive Router é uma camada opcional de planejamento de topologia. Ele recebe a decisão já produzida pelo `EnterpriseRouter` e pode acrescentar um plano de execução permitido para situações em que a forma de atendimento não é conhecida antecipadamente.

Ele não substitui o roteamento enterprise, o supervisor, o LangGraph, a extração de parâmetros, a clarification, os workflows transacionais, o MCP, a Saga ou o circuit breaker.

## Quando usar

Use o componente em:

- pesquisa e diagnóstico iterativo;
- comparação de informações;
- composição de especialistas;
- fan-out de consultas read-only;
- debate ou revisão controlada;
- casos em que a topologia pode variar, mas as opções continuam allowlisted.

Para cancelamento, pagamento, devolução, contratação, troca e outras operações mutáveis, prefira workflows determinísticos e mantenha o modo `bounded`.

## Arquitetura

```text
mensagem
  -> EnterpriseRouter
  -> precedência, estado, intent shift e parâmetros
  -> CognitiveRouter (opcional)
  -> CognitivePlan
  -> CognitiveCompiler (somente no modo dynamic)
  -> AgentWorkflow / supervisor / workflow transacional
```

O `EnterpriseRouter` continua responsável por agente, intenção, continuidade e precedência. O Cognitive Router apenas enriquece a decisão com uma topologia permitida.

## Componentes e contratos

### `CognitiveProtocol`

Representa uma topologia registrada pela aplicação. Define identificador, topologia, descrição, risco e se é transacional.

### `CognitivePlan`

É o plano lógico produzido pelo roteador. Contém protocolo, topologia, confiança, risco, necessidade de aprovação, capacidades, agentes delegados, justificativa e método de decisão.

### `CognitiveRouter`

Planeja a forma de execução sem escolher ferramentas, permissões ou agentes arbitrários. Pode usar regras determinísticas e, quando habilitado, um LLM somente para escolher entre protocolos registrados.

### `CognitiveEnterpriseRouter`

É o adaptador opt-in que executa o `EnterpriseRouter` legado e, depois, adiciona o plano cognitivo quando o turno não está em bypass, confirmação ou retomada de workflow.

### `CognitiveCompiledExecution`

Representa a execução concreta permitida: protocolo, entrypoint, rota, paralelismo máximo, iterações máximas e indicador transacional.

### `CognitiveCompiler`

Converte um `CognitivePlan` em `CognitiveCompiledExecution` usando exclusivamente builders registrados. Não cria agentes, ferramentas, permissões ou autorizações.

## Modos de execução

### Modo controlado — padrão

```python
router = CognitiveRouter(
    llm=llm,
    telemetry=telemetry,
    semantic=True,
    execution_mode="bounded",
)
```

O modo `bounded` preserva o planejamento allowlisted e o comportamento mais previsível. É o modo recomendado para agentes enterprise e operações de alto risco.

### Modo dinâmico — opt-in

```python
router = CognitiveRouter(
    llm=llm,
    telemetry=telemetry,
    semantic=True,
    execution_mode="dynamic",
)
```

No modo `dynamic`, o `CognitiveCompiler` associa o protocolo selecionado a um builder previamente registrado. A automação não é uma autorização para criar topologias arbitrárias.

Builders padrão:

| Protocolo | Entrypoint | Limite padrão |
|---|---|---|
| `direct_response` | agente | 1 execução |
| `specialist_fanout` | supervisor | até 4 especialistas |
| `debate` | supervisor | até 4 especialistas e 2 iterações |
| `loop_validation` | supervisor | até 3 iterações |
| `transactional_workflow` | workflow | workflow determinístico |
| `approval_gated_execution` | workflow | aprovação explícita |

## Precedência e segurança

Antes do Cognitive Router, o runtime deve resolver workflow pausado, transação ativa, confirmação, coleta de parâmetros, interrupção, mudança explícita de intenção e continuidade semântica. O plano cognitivo não pode ultrapassar essas decisões.

Se o protocolo não tiver builder, a resposta do LLM for inválida ou a confiança for insuficiente, o framework deve retornar ao caminho determinístico. Em operações transacionais, confirmação, idempotência, MCP, Saga, compensação e circuit breaker continuam sob controle do runtime.

## Exemplo de implementação

```python
from agent_framework.routing.cognitive_router import (
    CognitiveEnterpriseRouter,
    CognitiveRouter,
)

workflow = AgentWorkflow(
    settings=settings,
    router=CognitiveEnterpriseRouter(
        settings,
        llm=llm,
        telemetry=telemetry,
        cognitive_router=CognitiveRouter(
            llm=llm,
            telemetry=telemetry,
            execution_mode="bounded",
        ),
    ),
)
```

Para ativar a compilação dinâmica, altere somente `execution_mode` para `"dynamic"` depois de revisar os builders e os limites do domínio.

## Templates disponíveis

- `Tuning-Performance/Cognitive_Router`: template controlado, recomendado como ponto de partida.
- `Tuning-Performance/Cognitive_Router_Dynamic`: exemplo de opt-in dinâmico, com fan-out, debate, loop de validação e testes de compilação.
- `Tuning-Performance/Orchestrator_Agent`: referência de composição e delegação entre agentes.

## Como testar

1. Instale as dependências do template.
2. Configure o perfil de LLM e os servidores MCP necessários.
3. Inicie o backend com `uvicorn app.main:app --host 0.0.0.0 --port 8000`.
4. Teste uma consulta read-only e observe o `CognitivePlan`.
5. Teste um pedido transacional e confirme que a precedência transacional continua prevalecendo.
6. No template dinâmico, consulte o campo `compiled_execution` e valide entrypoint, rota e limites.

## Diagnóstico

Verifique os eventos de rota, o protocolo selecionado, o método de decisão, o `execution_mode`, o builder utilizado e os limites compilados. Quando houver loop, repetição ou troca indevida de agente, investigue primeiro a precedência do `EnterpriseRouter`, a continuidade semântica e o estado transacional; não atribua automaticamente o problema ao compilador.

## Referências

- [SPEC-023 — Cognitive Router opcional](../../../specs/SPEC-023-Cognitive-Router-Optional-Orchestration.md)
- [SPEC-024 — modo dinâmico de execução](../../../specs/SPEC-024-Cognitive-Dynamic-Execution-Mode.md)
- [Feature reference em português](../../features/pt-BR/20_cognitive_router.md)

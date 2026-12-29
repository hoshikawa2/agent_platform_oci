# Cognitive Router opcional — `agent_template_backend`

Esta variante demonstra o Cognitive Router como uma **classe opcional de
planejamento de topologia**. Ele não é uma chave global, não é obrigatório
para o framework e não substitui o `EnterpriseRouter`, o Supervisor, os
workflows, a coleta de parâmetros ou a Saga.

## Princípio de compatibilidade

O template principal continua sendo legado:

```python
workflow = AgentWorkflow(...)
```

O agente desta pasta opta pelo Cognitive Router por declaração de classe:

```python
cognitive_router = CognitiveRouter(
    llm=llm,
    telemetry=telemetry,
    semantic=True,
)

workflow = AgentWorkflow(
    ...,
    router=CognitiveEnterpriseRouter(
        settings,
        llm=llm,
        telemetry=telemetry,
        cognitive_router=cognitive_router,
    ),
)
```

Não existe `route_planner: cognitive` em YAML. A ausência da classe mantém o
comportamento anterior. A presença da classe identifica o uso.

## O que o Cognitive Router faz

O `EnterpriseRouter` primeiro faz o trabalho corporativo normal:

1. restaura o estado da sessão;
2. respeita workflow pausado e `expected_input`;
3. preserva parâmetros e confirmação;
4. avalia intent shift e abandono;
5. aplica route stickiness e continuidade semântica;
6. resolve multi-intent contra o catálogo autorizado;
7. seleciona agente e intent.

Somente depois disso o `CognitiveRouter` planeja uma topologia limitada e
registrada:

```text
mensagem → EnterpriseRouter → RouteDecision
                                ↓
                         CognitiveRouter
                                ↓
                 protocolo/topologia permitidos
                                ↓
                 grafo, supervisor ou workflow
```

Ele não altera o agente escolhido, não inventa tools e não autoriza uma
operação. O resultado é colocado em `RouteDecision.metadata["cognitive"]`:

```json
{
  "protocol": "transactional_workflow",
  "topology": "deterministic_transaction",
  "risk": "high",
  "approval_required": true,
  "capabilities": ["solicitar_devolucao"],
  "delegate_agents": ["orders_agent"]
}
```

## Exemplos de negócio

### 1. Telecom — comparação de fatura e plano

Mensagem:

```text
Compare minha fatura atual com o plano que eu tenho e diga onde estou pagando mais.
```

O Enterprise Router pode reconhecer billing e product como intenções
relacionadas. O Cognitive Router pode classificar a execução como
`specialist_fanout`; o workflow continua responsável por consolidar os
resultados, aplicar grounding e emitir a resposta.

### 2. Retail — devolução de pedido

Mensagem:

```text
Quero devolver o pedido PED-1001 porque desisti da compra.
```

O Cognitive Router seleciona `transactional_workflow`, mas a execução segue o
workflow determinístico de devolução: valida parâmetros, faz pré-validação,
solicita consentimento e só então chama MCP/Saga.

### 3. Suporte — comparação de alternativas

Mensagem:

```text
Compare as opções de troca e diga qual tem menor impacto para mim.
```

Quando o domínio permitir, a classe pode selecionar `debate`. Esse protocolo
deve ser usado somente para análise; qualquer alteração de pedido precisa
voltar ao workflow transacional e à confirmação.

### 4. Pesquisa — revisão iterativa

Mensagem:

```text
Monte um diagnóstico, revise as evidências e corrija o relatório até cumprir os critérios.
```

O protocolo `loop_validation` é adequado quando a saída pode ser revisada sem
efeitos externos irreversíveis.

## Parametrização em código

Os protocolos padrão podem ser usados diretamente:

```python
CognitiveRouter(llm=llm, semantic=True)
```

Um agente pode restringir o conjunto permitido sem YAML:

```python
from agent_framework.routing.cognitive_router import CognitiveProtocol, CognitiveRouter

router = CognitiveRouter(
    protocols=[
        CognitiveProtocol(
            "direct_response",
            "single_agent",
            "Resposta de um especialista.",
        ),
        CognitiveProtocol(
            "transactional_workflow",
            "deterministic_transaction",
            "Workflow transacional com confirmação.",
            risk="high",
            transactional=True,
        ),
    ],
    llm=llm,
    semantic=True,
)
```

Essa restrição é recomendada para domínios regulados. A classe não deve ter
acesso a protocolos que o agente não pode executar.

## Nuances e limites

- **Transações ativas:** a decisão de estado do `EnterpriseRouter` tem
  precedência. O Cognitive Router não pode roubar um turno de confirmação ou
  de coleta de parâmetros.
- **Intent shift:** o Enterprise Router detecta e registra a mudança; o
  Transaction State Controller invalida a proposta anterior. O Cognitive Router
  apenas escolhe a topologia da nova intenção.
- **Multi-intent:** o plano já validado pelo catálogo fornece os agentes
  permitidos. O Cognitive Router não cria agentes a partir do texto.
- **Clarification:** baixa confiança ou capacidade ausente deve resultar em
  esclarecimento, não em execução autônoma.
- **Saga e circuit breaker:** continuam no runtime, MCP Gateway e camada de
  observabilidade. Não pertencem ao Cognitive Router.
- **Depuração:** cada plano registra protocolo, topologia, método, confiança,
  capacidades e agentes delegados. Isso permite reproduzir a decisão.
- **Falha semântica:** se o LLM não retorna protocolo permitido, a classe usa
  a regra determinística segura. Ela nunca faz fallback silencioso para outro
  agente.
- **Operação irreversível:** `approval_required` é um sinal para o workflow;
  não é autorização. Consentimento e `admit` continuam obrigatórios.

## Execução

O código desta variante pode ser executado como o template normal. As
dependências, serviços MCP, endpoints, checkpoints e interface permanecem os
mesmos. Para validar apenas a classe sem OCI, use:

```bash
PYTHONPATH=libs/agent_framework/src:templates/agent_template_backend \
python Tuning-Performance/Cognitive_Router/scripts/demo_cognitive_router.py
```

Para uma execução com o provedor OCI, use o `.env` e os MCPs do template, e
inspecione `route_decision.metadata.cognitive` nos eventos de roteamento.

## Quando não usar

Use o workflow determinístico tradicional para cancelamento, pagamento,
contratação, alteração cadastral, concessão de crédito e outros fluxos em que a
topologia já é conhecida. O Cognitive Router é mais adequado para análise,
pesquisa, composição de especialistas e tarefas cuja estrutura não pode ser
definida antecipadamente.

Consulte a especificação em
`specs/SPEC-023-Cognitive-Router-Optional-Orchestration.md`.

## Modalidades de execução

O modo padrão é `execution_mode="bounded"`: o router planeja e registra a
topologia, enquanto a aplicação mantém a execução explícita. Existe também uma
variante demonstrativa com `execution_mode="dynamic"`, que usa
`CognitiveCompiler` para associar o plano a builders previamente registrados,
com limites de paralelismo, iteração e fallback seguro.

O modo dinâmico está documentado em
[`Cognitive_Router_Dynamic/agent_template_backend`](../Cognitive_Router_Dynamic/agent_template_backend/README.md)
e na [SPEC-024](../../specs/SPEC-024-Cognitive-Dynamic-Execution-Mode.md).
Para agentes de risco alto, mantenha o modo controlado.

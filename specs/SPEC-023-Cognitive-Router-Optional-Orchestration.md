# SPEC-023 — Cognitive Router e Planejamento Opcional de Topologia

**Status:** implementada no framework e no template de referência

**Escopo:** `libs/agent_framework/src/agent_framework/routing/cognitive_router.py`, `EnterpriseRouter`, `AgentWorkflow` e o template `Tuning-Performance/Cognitive_Router`.

## 1. Objetivo e motivação

O Cognitive Router é uma camada opcional de planejamento que escolhe **como organizar a execução** de uma solicitação quando a topologia adequada não é conhecida antecipadamente. Ele não decide qual agente pode atender a mensagem, não autoriza ferramentas e não executa operações de negócio.

O objetivo é permitir que um agente já roteado utilize uma forma de composição adequada ao problema — resposta direta, fan-out de especialistas, debate, revisão iterativa ou workflow transacional — sem obrigar todos os agentes da plataforma a adotarem comportamento cognitivo.

Esta separação atende três necessidades:

1. preservar o comportamento previsível de agentes legados;
2. permitir composição exploratória em casos de pesquisa, comparação e diagnóstico;
3. manter operações de negócio conhecidas sob workflows determinísticos, confirmação, idempotência e Saga.

## 2. Responsabilidades e fronteiras

| Camada / componente | Responsabilidade | O que não faz |
|---|---|---|
| Gateway | Normaliza transporte, identidade, sessão e contrato de entrada | Não escolhe topologia cognitiva nem contém regra de negócio |
| `EnterpriseRouter` | Resolve agente, intent, estado, continuidade, intent shift, route stickiness, multi-intent e precedência transacional | Não planeja fan-out/debate/loop |
| `CognitiveRouter` | Planeja uma topologia allowlisted depois da decisão enterprise | Não troca agente, não escolhe tool e não autoriza execução |
| Graph / Supervisor | Executa a topologia escolhida e coordena especialistas | Não substitui o roteamento enterprise |
| Transaction Runtime | Controla parâmetros, confirmação, MCP, idempotência, Saga, compensação e circuit breaker | Não delega autorização ao Cognitive Router |
| Observabilidade | Registra decisão, plano, método, confiança, risco e correlação | Não transforma evento em autorização de negócio |

O Cognitive Router fica na camada de roteamento, mas **não é um segundo roteador de agentes**. O contrato de agente e intent já foi resolvido quando ele é chamado.

## 3. Arquitetura

```text
Gateway / Channel Gateway
        │ mensagem normalizada, identidade e sessão
        ▼
EnterpriseRouter
        │ RouteDecision: agent, intent, domain, mcp_tools, metadata
        │ precedência de workflow, transação, continuidade e multi-intent
        ▼
CognitiveEnterpriseRouter (opt-in)
        │ chama CognitiveRouter.plan(...)
        ▼
CognitiveRouter
        │ CognitivePlan: protocol, topology, risk, confidence, delegates
        ▼
AgentWorkflow / Graph / Supervisor
        │ executa a topologia e preserva o estado
        ▼
Transaction Runtime → MCP → Saga / compensação / evidências
```

O `CognitiveEnterpriseRouter` chama primeiro `super().route(state)`. Somente depois da decisão existente ele adiciona `metadata["cognitive"]`. Em `route_bypassed` ou `workflow_resume`, a decisão é preservada sem criar uma topologia paralela.

## 4. Contratos

### 4.1 `CognitiveProtocol`

Define uma capacidade de planejamento permitida pela aplicação:

```python
@dataclass(frozen=True)
class CognitiveProtocol:
    protocol_id: str
    topology: str
    description: str
    risk: str = "low"
    transactional: bool = False
```

`protocol_id` é uma chave de catálogo. O LLM não pode inventar um protocolo fora desse catálogo.

### 4.2 `CognitivePlan`

Transporta o resultado do planejamento:

```python
@dataclass(frozen=True)
class CognitivePlan:
    protocol_id: str
    topology: str
    confidence: float
    risk: str
    approval_required: bool
    capabilities: tuple[str, ...]
    delegate_agents: tuple[str, ...]
    reason: str
    method: str
```

O método `as_dict()` produz a forma registrada em `RouteDecision.metadata`.

### 4.3 Extensão de `RouteDecision`

A decisão original continua válida e recebe apenas o plano adicional:

```python
decision.metadata["cognitive"] = {
    "protocol": "specialist_fanout",
    "topology": "supervisor_fanout",
    "confidence": 0.92,
    "risk": "medium",
    "approval_required": False,
    "capabilities": [],
    "delegate_agents": ["billing_agent", "product_agent"],
    "reason": "O plano multi-intent contém mais de um especialista autorizado.",
    "method": "heuristic"
}
```

`agent`, `intent`, `domain` e `mcp_tools` continuam pertencendo à decisão enterprise. O plano cognitivo não os sobrescreve.

## 5. Opt-in por código e compatibilidade

Não existe flag global obrigatória nem declaração YAML `route_planner`.

### Agente legado

```python
workflow = AgentWorkflow(
    settings,
    llm=llm,
    telemetry=telemetry,
    router=EnterpriseRouter(settings, llm=llm, telemetry=telemetry),
)
```

Esse agente permanece com o comportamento anterior.

### Agente com planejamento cognitivo

```python
from agent_framework.routing.cognitive_router import (
    CognitiveEnterpriseRouter,
    CognitiveRouter,
)

workflow = AgentWorkflow(
    settings,
    llm=llm,
    telemetry=telemetry,
    router=CognitiveEnterpriseRouter(
        settings,
        llm=llm,
        telemetry=telemetry,
        cognitive_router=CognitiveRouter(llm=llm, telemetry=telemetry, semantic=True),
    ),
)
```

A própria declaração da classe identifica o uso. A aplicação pode registrar somente os protocolos necessários, sem alterar os agentes que não utilizam a extensão.

## 6. Protocolos padrão e comportamento

| Protocolo | Topologia | Indicação | Risco |
|---|---|---|---|
| `direct_response` | `single_agent` | consulta simples ou resposta read-only | baixo |
| `specialist_fanout` | `supervisor_fanout` | partes independentes e consolidação | médio |
| `debate` | `debate_and_judge` | comparação crítica e alternativas | médio |
| `loop_validation` | `iterative_review` | revisão ou diagnóstico iterativo | médio |
| `transactional_workflow` | `deterministic_transaction` | operação com efeito e parâmetros | alto |
| `approval_gated_execution` | `approval_interrupt` | execução retida por consentimento | alto |

A heurística segue a seguinte precedência:

1. transação pendente, confirmação ou intenção de escrita;
2. operações multi-intent com mais de um especialista;
3. linguagem de comparação, alternativas ou crítica;
4. linguagem de revisão, validação ou iteração;
5. resposta direta.

Uma ferramenta MCP, isoladamente, não torna uma consulta transacional. Uma consulta `consultar_fatura` continua podendo ser `direct_response`; uma operação `cancelar_pedido` pode selecionar `transactional_workflow`.

## 7. Planejamento semântico e fail-safe

Quando `semantic=True` e um LLM está disponível, o modelo recebe somente a mensagem sanitizada, o agente e a intent já selecionados, e os protocolos registrados com suas descrições.

O modelo pode retornar apenas `protocol`, `confidence` e `reason`. Ele não recebe autoridade para escolher agente, ferramenta, identidade, política ou confirmação.

O framework volta à heurística quando o LLM não está configurado, a resposta não é JSON válido, o protocolo não está registrado, a confiança está abaixo do limite ou ocorre timeout/exceção no provider.

`approval_required` é um sinal de planejamento. Não equivale à confirmação do usuário e não permite executar uma tool por si só.

## 8. Integração com funcionalidades existentes

| Funcionalidade | Efeito da integração |
|---|---|
| Intent shift | continua sendo resolvido antes do plano cognitivo |
| Route stickiness | continua podendo manter ou preemptar o agente ativo |
| Multi-intent | fornece operações e especialistas que podem resultar em fan-out |
| Extração de parâmetros | permanece no EnterpriseRouter/runtime |
| Clarification | continua solicitando dados ausentes antes da execução |
| Supervisor | consolida fan-out/debate quando o graph selecionado o utiliza |
| Confirmation | continua sendo requisito de operações de efeito |
| MCP policy | continua autorizando e selecionando tools |
| Saga | continua coordenando compensações de workflows transacionais |
| Circuit breaker | continua protegendo sinks/integrações conforme a implementação |
| Observabilidade | recebe evento próprio e metadata correlacionável |

O Cognitive Router muda a forma de composição possível; não remove as garantias das funcionalidades relacionadas.

## 9. Fluxos de referência

### 9.1 Comparação de fatura e plano

```text
Mensagem: "compare minha fatura com meu plano"
→ EnterpriseRouter: intent autorizada e agente de domínio
→ MultiIntentPlanner: billing + product
→ CognitiveRouter: specialist_fanout
→ Supervisor: executa especialistas e consolida
→ resposta com evidências de cada especialista
```

### 9.2 Diagnóstico iterativo

```text
Mensagem: "analise a causa e revise até validar a hipótese"
→ EnterpriseRouter: agente de suporte/pesquisa
→ CognitiveRouter: loop_validation
→ graph: análise → revisão → critério de parada
```

### 9.3 Devolução de pedido

```text
Mensagem: "devolver o pedido PED-1001"
→ EnterpriseRouter: intent transacional
→ CognitiveRouter: transactional_workflow
→ clarification/parâmetros → confirmação
→ MCP/workflow → Saga e compensação se necessário
```

## 10. Observabilidade e eventos

O planejador emite `router.cognitive.plan` com sessão, agente, intent, protocolo, topologia, confiança, risco, capacidades, delegações, método e justificativa.

O evento não é uma autorização. Logs e traces devem correlacionar `session_id`, `message_id`, `workflow_id`, `agent_id`, `trace_id` e `turn_id`, sem registrar credenciais ou dados pessoais desnecessários.

## 11. Limites e não objetivos

Esta SPEC não cria um segundo catálogo de agentes, autorização baseada em LLM, execução MCP dentro do planejador, substituição do Supervisor/LangGraph, novo mecanismo de Saga, fallback silencioso para agente inexistente ou obrigatoriedade do Cognitive Router para agentes legados.

O planejamento cognitivo pode aumentar latência, custo, superfície de depuração e dificuldade de atribuir a causa de uma falha. Deve ser adotado somente quando a incerteza da topologia justificar esse custo.

## 12. Critérios de aceite e testes

1. Agente que instancia somente `EnterpriseRouter` não recebe metadata cognitiva.
2. `CognitiveEnterpriseRouter` preserva `agent`, `intent`, `domain` e `mcp_tools` da decisão enterprise.
3. Consulta read-only com MCP não é classificada automaticamente como transação.
4. Transação pendente e confirmação têm precedência sobre debate ou fan-out.
5. Multi-intent com especialistas autorizados produz `specialist_fanout`.
6. Comparação produz `debate` quando não há transação ativa.
7. Pedido de revisão produz `loop_validation`.
8. LLM semântico só consegue selecionar protocolos allowlisted.
9. Resposta inválida, baixa confiança ou falha do LLM usa heurística.
10. Nenhum MCP é executado pelo Cognitive Router.
11. O evento `router.cognitive.plan` é emitido com os campos de correlação.
12. Workflow pausado ou `route_bypassed` mantém a decisão original.

## 13. Referências

- [Manual do template Cognitive Router](../Tuning-Performance/Cognitive_Router/README.md)
- [Agent Runtime](SPEC-002-Agent-Runtime.md)
- [Canonical Contracts](SPEC-012-Canonical-Contracts.md)
- [Transactional Saga](SPEC-021-Transactional-Saga.md)
- [Timeouts and Resilience](SPEC-022-Timeouts-and-Resilience.md)
- [EnterpriseRouter](../libs/agent_framework/src/agent_framework/routing/enterprise_router.py)
- [Cognitive Router](../libs/agent_framework/src/agent_framework/routing/cognitive_router.py)
- [Agent Graph](../templates/agent_template_backend/app/workflows/agent_graph.py)
- [Índice de SPECs](README.md)

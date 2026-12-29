# Feature 20 — Cognitive Router

## O que é

O Cognitive Router é um planejador opcional de topologias. Depois que o roteamento enterprise identifica agente, intenção e estado, ele pode selecionar um protocolo registrado para organizar a execução.

## O que ele não faz

Não substitui o `EnterpriseRouter`, não faz autorização, não cria ferramentas, não troca a responsabilidade do agente de domínio e não ignora confirmação, parâmetros, Saga, MCP ou circuit breaker.

## Componentes

- `CognitiveProtocol`: catálogo de topologias permitidas.
- `CognitivePlan`: plano lógico com protocolo, risco, confiança e delegações.
- `CognitiveRouter`: planejador opcional.
- `CognitiveEnterpriseRouter`: integração opt-in com o roteador enterprise.
- `CognitiveCompiler`: compilador seguro do plano no modo dinâmico.
- `CognitiveCompiledExecution`: contrato da execução concreta e limitada.

## Modos

`bounded` é o padrão e deve ser usado em operações enterprise. `dynamic` é um opt-in de código que permite ao compiler associar protocolos a builders registrados. Ambos respeitam a precedência do runtime.

## Protocolos disponíveis

`direct_response`, `specialist_fanout`, `debate`, `loop_validation`, `transactional_workflow` e `approval_gated_execution`.

## Uso recomendado

Use em pesquisa, comparação, diagnóstico e composição de especialistas. Use workflows determinísticos para operações conhecidas e mutáveis.

## Documentação

- [Guia de desenvolvimento do Cognitive Router](../../developer/pt/18_cognitive_router.md)
- [SPEC-023](../../../specs/SPEC-023-Cognitive-Router-Optional-Orchestration.md)
- [SPEC-024](../../../specs/SPEC-024-Cognitive-Dynamic-Execution-Mode.md)
- [Template controlado](../../../Tuning-Performance/Cognitive_Router/README.md)
- [Template dinâmico](../../../Tuning-Performance/Cognitive_Router_Dynamic/agent_template_backend/README.md)

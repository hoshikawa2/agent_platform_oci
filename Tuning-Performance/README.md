# Tuning-Performance

Variantes e documentos de referência para comparar funcionalidades e impacto de performance.

- `Normal`: baseline do template.
- `Route_Stickness`: continuidade de rota, handoff e políticas transacionais conversacionais.
- `Long_Term_Memory`: memória de longo prazo.
- `Deterministic_Transactional_Workflow`: transações multi-etapas executadas por workflow LangGraph determinístico após clarification e confirmação.
- `Transaction_Evidence`: persistência e correlação de resultados transacionais como evidência operacional para turnos posteriores e groundedness.
- `Transaction_Pre_Validation`: pré-validação MCP side-effect-free antes da confirmação transacional; regras de elegibilidade permanecem no domínio.
- `Multi_Item_MCP`: operações MCP sobre listas de produtos/pedidos/serviços/ativos com confirmação única, canonicalização e resultado por item (`SUCCESS` / `PARTIAL_SUCCESS` / `FAILED`), sem criar motor multi-item no agente.

## Saga transacional com compensação

O runtime compartilhado do framework executa workflows determinísticos em modo Saga. A operação lógica continua exigindo confirmação explícita; o runtime então executa as etapas MCP configuradas e, se uma falhar, chama os serviços compensatórios em ordem inversa. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e configure `WORKFLOWS_PATH=./workflows`. O fluxo de demonstração `checkout_saga` e as ferramentas `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment` e `validate_checkout` estão incluídos neste template.

Para selecionar a Saga em `config/tool_policies.yaml`, use `execution.mode: saga` e aponte para o workflow. Tools de compensação devem ser `internal`, não pedir confirmação e aceitar uma chave de idempotência. O servidor MCP de varejo incluído demonstra reserva, cobrança, estorno e liberação; ele mantém estado somente em memória. Em produção, implemente idempotência e estado duráveis nos serviços de negócio e configure persistência/checkpoint compatível com sua política operacional.

Consulte [Workflows transacionais avançados](../docs/developer/pt/13_workflows_transacionais_avancados.md) para o contrato, recuperação e limites operacionais.


## Saga compartilhada

O modo Saga agora pertence ao runtime compartilhado em `libs/agent_framework`; todos os templates sob `Tuning-Performance` e `templates/agent_template_backend*` recebem o mesmo caminho de execução. Os templates incluem `workflows/checkout_saga.v1.yaml`, o marcador `.active.yaml`, catálogo e políticas MCP de exemplo. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` para executar. A amostra de compensação é idempotente dentro do processo, mas mantém dados apenas em memória.

## Orchestrator Agent

[English](Orchestrator_Agent/README.md) | [Português — execução do zero](Orchestrator_Agent/README_pt.md)

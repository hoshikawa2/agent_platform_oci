# Offline Workflow Regression

O backend de produção de `WorkflowRuntime` continua sendo **LangGraph**. A ausência do pacote `langgraph` em produção é erro de configuração.

Para builders restritos/offline, o runtime aceita `allow_deterministic_fallback=True`. Esse modo é deliberadamente opt-in e existe somente para exercitar a DSL do framework (actions, edges, condições, pause/resume e trace) quando a dependência externa não pode ser instalada. Ele não é selecionado automaticamente.

Exemplo de teste:

```python
runtime = WorkflowRuntime(
    repository,
    actions=registry,
    allow_deterministic_fallback=True,
)
first = await runtime.arun("workflow", payload)
assert first.status == "PAUSED"
final = await runtime.aresume("workflow", first.execution_id, {"resposta": "SIM"})
assert final.status == "COMPLETED"
```

O objetivo é não transformar indisponibilidade de rede/PyPI em `pytest.skip`, sem mascarar o requisito de LangGraph do runtime de produção.

## Saga transacional com compensação

O runtime compartilhado do framework executa workflows determinísticos em modo Saga. A operação lógica continua exigindo confirmação explícita; o runtime então executa as etapas MCP configuradas e, se uma falhar, chama os serviços compensatórios em ordem inversa. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e configure `WORKFLOWS_PATH=./workflows`. O fluxo de demonstração `checkout_saga` e as ferramentas `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment` e `validate_checkout` estão incluídos neste template.

Para selecionar a Saga em `config/tool_policies.yaml`, use `execution.mode: saga` e aponte para o workflow. Tools de compensação devem ser `internal`, não pedir confirmação e aceitar uma chave de idempotência. O servidor MCP de varejo incluído demonstra reserva, cobrança, estorno e liberação; ele mantém estado somente em memória. Em produção, implemente idempotência e estado duráveis nos serviços de negócio e configure persistência/checkpoint compatível com sua política operacional.

Consulte [Workflows transacionais avançados](../../docs/developer/pt/13_workflows_transacionais_avancados.md) para o contrato, recuperação e limites operacionais.

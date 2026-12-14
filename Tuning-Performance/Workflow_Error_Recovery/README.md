# Workflow Error Recovery

O `WorkflowRuntime` preserva o último snapshot válido do LangGraph e, nesta versão, também expõe `error_details` estruturado quando a exceção externa oferece campos como `status_code`, `body` e `attempts`.

Isso permite que o domínio diferencie erro técnico de erro de negócio sem acoplar o framework ao provider. O framework continua responsável por runtime/checkpoint/trace; o domínio interpreta apenas o contrato do seu provider.

Exemplo conceitual:

```python
result = await runtime.arun("workflow_transacional", payload)
if result.status == "FAILED":
    print(result.output)         # nodes concluídos antes da falha
    print(result.trace)          # trace parcial
    print(result.error)          # mensagem humana/técnica
    print(result.error_details)  # status/body/attempts se disponíveis
```

## Saga transacional com compensação

O runtime compartilhado do framework executa workflows determinísticos em modo Saga. A operação lógica continua exigindo confirmação explícita; o runtime então executa as etapas MCP configuradas e, se uma falhar, chama os serviços compensatórios em ordem inversa. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e configure `WORKFLOWS_PATH=./workflows`. O fluxo de demonstração `checkout_saga` e as ferramentas `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment` e `validate_checkout` estão incluídos neste template.

Para selecionar a Saga em `config/tool_policies.yaml`, use `execution.mode: saga` e aponte para o workflow. Tools de compensação devem ser `internal`, não pedir confirmação e aceitar uma chave de idempotência. O servidor MCP de varejo incluído demonstra reserva, cobrança, estorno e liberação; ele mantém estado somente em memória. Em produção, implemente idempotência e estado duráveis nos serviços de negócio e configure persistência/checkpoint compatível com sua política operacional.

Consulte [Workflows transacionais avançados](../../docs/developer/pt/13_workflows_transacionais_avancados.md) para o contrato, recuperação e limites operacionais.

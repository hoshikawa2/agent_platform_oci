# Agent Template Backend — Pause/Resume Workflow

Exemplo autocontido de um agente que usa o motor genérico de workflows do
`agent_framework_oci`.

O arquivo `workflows/confirmacao.v1.yaml` demonstra:

- `pause`;
- `expected_input`;
- `allowed_values`;
- `normalize`;
- `reprompt`;
- `semantic_classifier`;
- `resume_from`.

O framework não conhece `SIM`, `NAO` nem a regra de negócio. O agente declara
os valores e o prompt no YAML. Quando a fala não corresponde literalmente a uma
opção, `semantic_classifier` classifica usando o prompt do agente e o framework
aceita somente uma saída presente em `allowed_values`; qualquer outra saída usa
o `reprompt`. O mesmo mecanismo funciona com qualquer quantidade de opções.

Execute os testes a partir desta pasta:

```bash
pytest -q
```

## Saga transacional com compensação

O runtime compartilhado do framework executa workflows determinísticos em modo Saga. A operação lógica continua exigindo confirmação explícita; o runtime então executa as etapas MCP configuradas e, se uma falhar, chama os serviços compensatórios em ordem inversa. Ative `ENABLE_TRANSACTIONAL_WORKFLOWS=true` e configure `WORKFLOWS_PATH=./workflows`. O fluxo de demonstração `checkout_saga` e as ferramentas `reserve_inventory`, `release_inventory`, `charge_payment`, `refund_payment` e `validate_checkout` estão incluídos neste template.

Para selecionar a Saga em `config/tool_policies.yaml`, use `execution.mode: saga` e aponte para o workflow. Tools de compensação devem ser `internal`, não pedir confirmação e aceitar uma chave de idempotência. O servidor MCP de varejo incluído demonstra reserva, cobrança, estorno e liberação; ele mantém estado somente em memória. Em produção, implemente idempotência e estado duráveis nos serviços de negócio e configure persistência/checkpoint compatível com sua política operacional.

Consulte [Workflows transacionais avançados](../../../docs/developer/pt/13_workflows_transacionais_avancados.md) para o contrato, recuperação e limites operacionais.

# Correção do registro de actions de workflow / Workflow action registration fix

## Causa / Root cause

O erro `Action de workflow não registrada: validar_pedido` ocorre porque a
implementação de domínio já existe em `app/workflow_actions/devolucao.py`, mas
seu módulo não era importado pelo runtime local de cinco templates. Os
decoradores `@workflow_action` registram as funções no `DEFAULT_WORKFLOW_ACTIONS`
somente quando o módulo é carregado. O runtime compartilhado usa esse registro.

The domain actions already existed, but five template runtime shims did not
import their registration module. The deterministic transactional workflow
example already contained the correct import.

## Correção / Fix

Restaurado `import app.workflow_actions` em `app/agents/runtime.py` de:

- `templates/agent_template_backend`
- `templates/agent_template_backend_en`
- `Tuning-Performance/Authentication/agent_template_backend_authentication`
- `Tuning-Performance/Transaction_Evidence/agent_template_backend`
- `Tuning-Performance/Transaction_Pre_Validation/agent_template_backend`

O exemplo `Deterministic_Transactional_Workflow` já registra as actions e foi
mantido. O core, as políticas de confirmação, as definições YAML, as actions
Saga, o JEV, a memória e o RAG não foram alterados. Não há action duplicada nem
registro de domínio inserido no core genérico.

## Validação / Verification

Novo teste `tests/unit/test_template_workflow_action_registration.py`: cada um
dos seis templates é carregado em processo Python independente, pelo import
real do SupportAgent. Verifica as actions locais dos workflows ativos (incluindo
compensações locais, quando declaradas), executa `solicitar_devolucao` pela
policy YAML e verifica que o pedido vazio não executa `registrar_devolucao`.

Na execução de validação deste pacote, 6 casos novos + 2 testes de diagnóstico
passaram. O ambiente não possui LangGraph: o teste usou o backend determinístico
fallback existente, sem conexão a serviços externos. Quando LangGraph estiver
instalado, o mesmo teste utiliza o backend LangGraph. Não foi validado o fluxo
HTTP/A2A completo nem o acesso externo a MCP, JEV ou KBDB.

A devolução do template é uma demonstração: `validar_pedido` verifica a presença
do ID e `registrar_devolucao` gera protocolo de exemplo. Não constitui integração
real de devolução, e esta correção não muda esse comportamento.

## Como testar / How to test

Da raiz do projeto, com as dependências instaladas:

```bash
PYTHONPATH="$PWD/libs/agent_framework/src:$PWD/templates/agent_template_backend" \
  python -m pytest -q tests/unit/test_template_workflow_action_registration.py
```

No diretório do template padrão, após atualizar os arquivos e reiniciar o backend:

```bash
python -c "from app.agents.support_agent import SupportAgent; from agent_framework.workflows import DEFAULT_WORKFLOW_ACTIONS as r; print(r.get('validar_pedido'), r.get('registrar_devolucao'))"
```

Repetir a solicitação de devolução em uma sessão nova e confirmar. O workflow
`devolucao_pedido` deve executar as duas actions e retornar `COMPLETED`, com
protocolo de exemplo `DEV-PED-1001`. Se houver erro em outra etapa (por exemplo,
conexão KBDB), investigá-lo separadamente. Não desabilitar as proteções
transacionais para contornar o problema.

# Template de agente orquestrador — laboratório do zero

Um agente de negócio pode delegar a execução a outros agentes sem transformar o Agent Gateway em um motor de regras de negócio. O template reutiliza o backend canônico, sua API, guardrails, memória, checkpoints e telemetria, substituindo o grafo por um workflow especializado. O supervisor local decide dentro de um agente; o Global Supervisor resolve o backend disponível; o orquestrador decide qual agente deve executar a demanda. Não é necessário um novo tipo de servidor.

![Arquitetura](diagrams/architecture.svg)

## 1. Pré-requisitos
Linux/macOS ou WSL2, Bash, Python 3.11+, pip, portas locais livres (7000, 8000, 8003, 8010, 8080, 8100, 8200, 8300). Execute na raiz do ZIP extraído. Não use o `.env` de produção neste laboratório. Os MCPs são simuladores HTTP locais, não sistemas reais; não use dados de clientes. O modo mock não precisa de OCI, Redis ou banco externo.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e libs/agent_framework
python -m pip install -r templates/agent_template_backend/requirements.txt \
  -r apps/agent_gateway/requirements.txt -r apps/channel_gateway/requirements.txt \
  -r apps/mcp_gateway/requirements.txt \
  -r mcp/servers/telecom_mcp_server/requirements.txt \
  -r mcp/servers/retail_mcp_server/requirements.txt
```

## 2. Inicialização automática (todos os serviços)

```bash
bash Tuning-Performance/Orchestrator_Agent/scripts/start.sh
```

O script inicia os dois MCPs, MCP Gateway, um único backend original, Agent Gateway, orquestrador, Channel Gateway e frontend. Aguarda os endpoints de saúde antes de avançar. Ctrl+C encerra os processos iniciados pelo script. Logs em `.run/<porta>.log`. Para testar somente a delegação, sem MCP: `ENABLE_MCP_TOOLS=false bash Tuning-Performance/Orchestrator_Agent/scripts/start.sh`.

## 3. Inicialização manual (um terminal por processo)

Em **cada** novo terminal, a partir da raiz, execute primeiro:

```bash
source .venv/bin/activate
source Tuning-Performance/Orchestrator_Agent/scripts/demo-env.sh
D="$ROOT/Tuning-Performance/Orchestrator_Agent"
```

Execute os blocos abaixo em terminais separados, na ordem indicada; aguarde `/health` ou `/ready` antes de seguir.

```bash
# T1 — Telecom MCP Server
cd "$ROOT/mcp/servers/telecom_mcp_server"
python -m uvicorn main:app --host 127.0.0.1 --port 8100
```
```bash
# T2 — Retail MCP Server
cd "$ROOT/mcp/servers/retail_mcp_server"
python -m uvicorn main:app --host 127.0.0.1 --port 8200
```
```bash
# T3 — MCP Gateway
cd "$ROOT/apps/mcp_gateway"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8300
```
```bash
# T4 — backend original: ambos os perfis, um processo
(cd templates/agent_template_backend && MCP_GATEWAY_AGENT_ID=orchestrator_demo_backend python -m uvicorn app.main:app --host 127.0.0.1 --port 8000)
```
```bash
# T5 — Agent Gateway
cd "$ROOT/apps/agent_gateway"
BACKENDS_CONFIG_PATH="$D/config/backends.yaml" GLOBAL_ROUTING_MODE=router \
python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```
```bash
# T6 — Orchestrator Agent (backend especializado)
cd "$D"
ENABLE_MCP_TOOLS=false MCP_GATEWAY_ENABLED=false AGENT_GATEWAY_URL=http://127.0.0.1:8010 \
ORCHESTRATOR_TIMEOUT_SECONDS=150 python -m uvicorn app.main:app --host 127.0.0.1 --port 8003
```
```bash
# T7 — Channel Gateway (frontend envia GatewayRequest já normalizado)
cd "$ROOT/apps/channel_gateway"
AGENT_FRAMEWORK_BASE_URL=http://127.0.0.1:8003 DEFAULT_AGENT_ID=orchestrator \
CHANNEL_GATEWAY_RUNTIME_MODE=proxy REQUEST_TIMEOUT_SECONDS=180 \
CORS_ORIGINS=http://127.0.0.1:8080,http://localhost:8080 \
python -m uvicorn app.main:app --host 127.0.0.1 --port 7000
```
```bash
# T8 — agent_frontend (variante estática do frontend nativo)
cd "$D/frontend"
python -m http.server 8080 --bind 127.0.0.1
```

Abra http://127.0.0.1:8080. Backend URL = `http://127.0.0.1:7000`, Agent = `orchestrator`, SSE desmarcado. O frontend nativo usa `/gateway/message`; por isso o Channel Gateway está em modo proxy. Para canais com payload bruto, use modo adapter e `/channels/web/message`, não o frontend nativo sem adaptação. A2A não é necessário neste laboratório; `agent_frontend_a2a` exigiria um ingresso A2A compatível que preserve o orquestrador como primeiro agente, não apenas apontar para o Agent Gateway dos subordinados.


### Backend compartilhado e configuração habitual

Não há `prepare.py`, overlay ou cópias geradas. O backend original é iniciado uma única vez e carrega os dois perfis do seu `config/agents.yaml`. O catálogo aponta ambos para `shared_backend`. O orquestrador é uma aplicação ASGI independente, já disponível em `Tuning-Performance/Orchestrator_Agent/app`.

Se já utiliza um `.env` próprio, mantenha seu comando habitual de inicialização do backend. Por exemplo, a partir da raiz, com caminhos de configuração relativos ao diretório do backend:

```bash
(cd templates/agent_template_backend && python -m uvicorn app.main:app --env-file ../../.env --port 8000)
```

Esse comando é uma alternativa ao T4 do laboratório, não um segundo backend. Para usar `--app-dir` a partir da raiz, os caminhos de configuração do seu `.env` devem apontar para os arquivos do template (inclusive os caminhos internos dos perfis); `--app-dir` não altera o diretório de trabalho. O modo mock do laboratório usa os exports de `demo-env.sh`, não requer `.env`.

**Limitação MCP:** o router atual usa `MCP_GATEWAY_AGENT_ID` fixo por processo. O laboratório utiliza `orchestrator_demo_backend` como identidade técnica compartilhada; as tools do MCP Gateway de exemplo têm `allowed_agents: []`. Isso não equivale à autorização por perfil. Para produção com ACLs distintas por agente, use processos separados ou implemente propagação segura da identidade por chamada; não reutilize esta identidade compartilhada como fronteira de segurança. O core não foi alterado.

## 4. Testes

```bash
for p in 8100 8200 8300 7000; do curl -fsS http://127.0.0.1:$p/health; echo; done
for p in 8000 8003 8010; do curl -fsS http://127.0.0.1:$p/ready; echo; done
curl -fsS http://127.0.0.1:8010/agents
curl -fsS http://127.0.0.1:8010/agents/telecom_contas/readiness
curl -fsS http://127.0.0.1:8010/agents/retail_orders/readiness
python Tuning-Performance/Orchestrator_Agent/scripts/smoke.py
python -m pytest -q Tuning-Performance/Orchestrator_Agent/tests
```

```bash
curl -fsS http://127.0.0.1:7000/gateway/message -H 'Content-Type: application/json' -d '{"channel":"web","agent_id":"orchestrator","tenant_id":"default","payload":{"message":"Quero consultar minha fatura","session_id":"demo-contas-1","message_id":"m1","user_id":"demo","business_context":{"customer_key":"11999999999","contract_key":"3000131180"}}}'
```

Teste `Quero rastrear meu pedido` em **nova sessão**; deve selecionar `retail_orders`. `Olá` em nova sessão deve pedir esclarecimento. `fatura e pedido` em nova sessão deve pedir esclarecimento no modo determinístico. Na mesma sessão, a vinculação ao filho permanece, inclusive para respostas curtas. O laboratório não implementa troca automática de agente, fan-out, agregação ou confirmação distribuída. Para testar outro domínio, altere o Session ID no frontend. Verifique logs do backend e MCP Gateway para comprovar execução de ferramenta; uma resposta mock por si só não comprova tool calling.

## 5. Customização e boas práticas

| Arquivo | Responsabilidade |
|---|---|
| `config/orchestrator.yaml` | Allowlist, palavras-chave, descrições e modo deterministic/hybrid. |
| `config/backends.yaml` | Catálogo real, URLs e agent_id; não cadastrar o próprio orquestrador. |
| `app/orchestrator_graph.py` | Nodes de seleção e delegação, guardrails e persistência. |
| `app/orchestrator.py` | Cliente HTTP, readiness, identidade do retorno e sessão filha. |
| `app/main.py` | Entrada ASGI pronta, derivada do backend canônico. |
| `llm_profiles.yaml` e `templates/agent_template_backend/llm_profiles.yaml` | Perfis LLM; configurar provider e credenciais externamente para testar hybrid real. |

Após editar a configuração, pare o laboratório e execute novamente o script. O modo hybrid tenta classificação semântica quando não há rota determinística; o resultado precisa pertencer à allowlist. O mock não valida qualidade semântica. Para adicionar agente, crie seu perfil real, backend e entrada correspondente nos dois YAMLs e no catálogo e, se necessário, no script de inicialização.

O cliente usa endpoint fixo, readiness por agente, ID filho derivado da sessão pai e agente, mensagem filha derivada do ID do turno e contexto permitido. Não propaga confirmações, histórico ou estado transacional do pai. Não repete POST automaticamente. Em timeout, trate o resultado como incerto. Para produção: autenticação serviço a serviço, TLS, autorização por tenant, armazenamento durável, lock por sessão, deduplicação e reconciliação de transações, deadline total, limites de delegação e políticas de troca de agente. O exemplo usa memória volátil, um processo por serviço, transações desabilitadas e HTTP local; não é uma implementação pronta para produção nem do Alexandria completo.

### Configuração passo a passo do roteamento híbrido

O objetivo é evitar chamadas à LLM quando uma regra inequívoca já resolve a seleção, mantendo cobertura para solicitações expressas com outras palavras. O modo padrão do template continua `deterministic`. Para habilitar o fallback semântico, edite `Tuning-Performance/Orchestrator_Agent/config/orchestrator.yaml`:

```yaml
mode: hybrid
targets:
  telecom_contas:
    description: Faturas, pagamentos, planos e serviços de telecom.
    keywords: [fatura, conta, boleto, pagamento, plano, internet, telecom, serviço]
  retail_orders:
    description: Pedidos, entrega, troca e devolução de varejo.
    keywords: [pedido, entrega, rastreio, compra, troca, devolução, garantia, varejo]
```

As chaves de `targets` são IDs permitidos de agentes, não nomes de backends. `keywords` são comparadas sem distinção de maiúsculas ou acentos, com limites de palavra; não há stemming. `description` descreve a competência do agente para a LLM. Mantenha descrições distintas, claras e alinhadas ao catálogo `config/backends.yaml` e aos perfis reais do backend subordinado.

#### Perfil LLM

Edite somente a entrada `supervisor` em `Tuning-Performance/Orchestrator_Agent/llm_profiles.yaml`, preservando os demais perfis. Exemplo com os valores originais do template:

```yaml
profiles:
  supervisor:
    provider: oci_openai
    model: openai.gpt-4.1
    temperature: 0
    max_tokens: 700
```

Para OCI SDK nativo, use `provider: oci_sdk` com endpoint e autenticação correspondentes; para OCI OpenAI-compatible, mantenha `oci_openai` e endpoint com `/openai/`. Configure as credenciais externamente. Um modelo menor, como `openai.gpt-4.1-mini`, pode ser avaliado para reduzir custo e latência. O perfil `router` dos agentes subordinados é independente. O script `demo-env.sh` usa `mock` como default de `LLM_PROVIDER` se não houver variável exportada e não carrega automaticamente o `.env` da raiz; garanta que o provider efetivo e os perfis de ambos os processos sejam compatíveis com o ambiente. Reinicie o laboratório após alterar a política ou os perfis.

#### Fluxo de decisão

```mermaid
flowchart TD
    A[Mensagem sanitizada] --> B{Replay do último message_id?}
    B -->|Sim| R[Reutilizar resultado]
    B -->|Não| C{Agente vinculado?}
    C -->|Sim| V{ID ainda permitido?}
    V -->|Sim| I[Invocar via Agent Gateway]
    V -->|Não| Q[Solicitar clarificação]
    C -->|Não| D{Quantos agentes correspondem às keywords?}
    D -->|Um| I
    D -->|Vários| Q
    D -->|Nenhum| E{Modo hybrid?}
    E -->|Não| Q
    E -->|Sim| F[LLM: perfil supervisor]
    F --> G{Resposta é ID exato permitido?}
    G -->|Sim| I
    G -->|Não ou falha| Q
    I --> H[Guardrails de saída e persistência]
    Q --> H
    R --> H
```

A LLM não é chamada para desempatar múltiplas correspondências. O prompt de sistema é montado em `OrchestratorWorkflow.select_agent()` (`app/orchestrator_graph.py`), com um mapa JSON de IDs e descrições e a instrução `Classify only. Return exactly one allowed agent ID or NONE:`. A mensagem sanitizada é enviada como mensagem de usuário. A resposta, após `strip()`, precisa ser exatamente um ID da allowlist; `NONE`, texto adicional, ID desconhecido ou exceção levam à clarificação. Não há score de confiança, modo exclusivamente LLM nem configuração YAML do prompt nesta versão. Para mudar o prompt, customize esse método, preservando a validação de IDs e a autorização fora da LLM.

#### Testes de aceitação

Use uma sessão nova para cada linha, exceto o teste de continuidade. Os resultados semânticos são expectativas a validar com um provider real, não garantias do modelo.

| Mensagem | Caminho esperado em hybrid |
|---|---|
| Quero minha fatura | Determinístico: `telecom_contas` |
| Quero rastrear meu pedido | Determinístico: `retail_orders` |
| Quanto devo à operadora? | Semântico: espera-se `telecom_contas` |
| Onde está a encomenda que fiz? | Semântico: espera-se `retail_orders` |
| fatura e pedido | Clarificação, sem LLM de seleção |
| Qual a capital da França? | Semântico: espera-se `NONE` e clarificação |
| Qual o vencimento? (mesma sessão de fatura) | Reutiliza `telecom_contas` e sessão filha |

No frontend, altere o Session ID para cada teste independente. Compare os mesmos casos em `deterministic`: sem keywords e sem vínculo, deve haver clarificação. Nos logs da porta 8003, acompanhe `select_agent`, chamadas LLM (perfil `supervisor`, quando instrumentado) e `orchestrator.delegation` com `target` e `status`; confira a sessão filha nos logs da porta 8000. HTTP 200 isoladamente não comprova seleção correta nem sucesso da operação. O mock não valida classificação semântica. Para testar falha da LLM, simule exceção no provider em teste isolado de `select_agent`; espere clarificação e nenhuma delegação.

#### Customização do workflow

`OrchestratorWorkflow` herda `AgentWorkflow` e usa `OrchestratorState`, derivado de `AgentState`. Customize `_build_graph()` em `app/orchestrator_graph.py`, como em um agente de negócio: registre nodes com `graph.add_node(nome, self._node(nome, metodo))`, defina edges e retornos de estado, e acrescente campos tipados em `OrchestratorState` quando necessário. Por exemplo, insira um node de enriquecimento de contexto entre `load_long_term_memory` e `select_agent`, ou um node de adequação de resposta entre `invoke_agent` e `output_guardrails`. São extensões a implementar, não nodes existentes. Preserve os desvios de bloqueio, clarificação e replay, a allowlist, o isolamento da sessão filha, a validação final, a persistência e a compilação com checkpointer. Não altere o core para essas regras de negócio.

## Documentação oficial
- [Developer 17](../../docs/developer/pt/17_orquestracao_de_agentes.md)
- [Feature 19](../../docs/features/pt-BR/19_agent_orchestration.md)

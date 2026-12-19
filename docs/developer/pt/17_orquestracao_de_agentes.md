# 17 — Orquestração hierárquica de agentes

## Motivação e responsabilidades
Um agente orquestrador é um agente de negócio que decide **quem** executa uma demanda, aplica políticas antes e depois da delegação e mantém continuidade. Existe para evitar que regras de domínio contaminem o Agent Gateway, que cada canal implemente roteamento próprio ou que um único agente concentre todas as ferramentas e prompts. A composição permite equipes, configurações e deployments independentes. Não é um novo gateway nem substitui o supervisor local.

| Componente | Responsabilidade |
|---|---|
| Channel Gateway | Ingresso, normalização/proxy e transporte; aponta ao orquestrador. |
| OrchestratorWorkflow | Seleção de domínio, continuidade, delegação e políticas de entrada/saída. |
| Agent Gateway / Global Supervisor | Resolve agent_id no catálogo, encaminha ao backend e verifica prontidão. |
| AgentWorkflow / supervisor local | Decide intents, ferramentas, RAG, confirmação e transações dentro do agente subordinado. |
| MCP Gateway / MCP Server | Autoriza e executa ferramentas; não decide a delegação. |

## Arquitetura visual
![Arquitetura do laboratório](../../../Tuning-Performance/Orchestrator_Agent/diagrams/architecture.svg)

O frontend (8080) envia ao Channel Gateway (7000), que encaminha ao orquestrador (8003). Este chama a API nativa do Agent Gateway (8010). Os perfis telecom_contas e retail_orders compartilham o backend original (8000). O backend chama MCP Gateway (8300), que acessa os simuladores Telecom (8100) e Retail (8200). O retorno percorre o caminho inverso. Não há registro do orquestrador no catálogo subordinado.

## Quando utilizar
| Caso | Benefício | Escopo atual |
|---|---|---|
| Atendimento unificado telecom/varejo | Selecionar especialista sem expor a topologia ao canal | Implementado |
| Triagem de contas, ofertas e suporte | Política de entrada centralizada | Adicionar perfis e catálogo |
| Concierge com persona, benefícios e atendimento | Pré-processamento e pós-processamento próprios | Extensão de nodes; não incluída |
| Processo envolvendo vários especialistas ou Saga distribuída | Coordenação de dependências e compensações | Extensão futura; não implementada |

Se apenas precisa encaminhar por domínio, use o Agent Gateway diretamente. Se os subagentes pertencem ao mesmo workflow e compartilham o ciclo de vida, considere composição local (capítulo 16). O orquestrador adiciona uma chamada de rede e um checkpoint; justifica-se quando há política de negócio transversal.

## Implementação e leitura do código
O template é uma aplicação ASGI independente derivada do backend canônico. `app/main.py` importa `OrchestratorWorkflow as AgentWorkflow`, mantendo a API e o ciclo de vida do backend. Não há geração de cópias nem alteração do core. Os arquivos abaixo são relativos ao laboratório.

| Símbolo | Como funciona e por que existe |
|---|---|
| `orchestrator.py::normalized` | casefold + NFKD e remoção de marcas combinantes; reduz variação de acentos e caixa. |
| `load_policy` | Lê YAML de ORCHESTRATOR_POLICY ou config/orchestrator.yaml; rejeita allowlist vazia, IDs inválidos, orchestrator e modo desconhecido. |
| `matching_targets` | Regex com fronteiras de palavra e termos normalizados; devolve todos os candidatos. |
| `select_target` | Prioriza vínculo ativo válido; sem vínculo exige exatamente um candidato. Ambiguidade não dispara ferramenta. |
| `child_session` | SHA-256 de conversation_key e target, prefixo delegated-; sessão estável por par, sem reutilizar sessão pai. |
| `AgentGatewayClient.__init__` | URL fixa de ambiente, timeout padrão 150 s, token Bearer opcional, transporte injetável para testes. |
| `AgentGatewayClient.invoke_agent` | Valida alvo, cria sessão e message_id derivados, filtra contexto, consulta readiness, faz POST e verifica texto e metadata.agent_id. Não repete POST automaticamente. |
| `OrchestratorState` | Estende AgentState com delegated_agent, delegation_status, delegation_message_id e delegation_answer. |
| `OrchestratorWorkflow._build_graph` | Registra nodes e edges, reutiliza guardrails, memória, judge, persistência e compila com checkpointer do framework. |
| `select_agent` | Detecta replay pelo último message_id; usa regra determinística; em hybrid, só sem matches e sem vínculo consulta perfil supervisor, aceitando apenas ID permitido. Falha ou ambiguidade gera clarificação. |
| `invoke_agent` | Chama cliente; em falha tratada marca uncertain e orienta não repetir; em sucesso marca returned; emite orchestrator.delegation. |
| `ainvoke` | Limpa campos transitórios de resposta/guardrails/judge a cada turno, preservando vínculo e campos de replay no checkpoint. |

### Grafo e estados
```text
START -> input_guardrails -> load_long_term_memory -> select_agent
            | blocked                                 | selected
            |                                         v
            |                                    invoke_agent
            |                                         |
            +----------> output_guardrails <----------+
                              ^ (clarification/replay também chegam aqui)
                              | 
                         select_agent (skip)
output_guardrails -> judge -> persist_long_term_memory -> persist -> END
                  -> persist -> END (bloqueado)
```
`selected` autoriza a chamada; `returned` indica retorno textual validado, não commit de negócio; `uncertain` indica resultado não confirmado; `clarification` evita chamada; `replay` reutiliza a última resposta registrada (ou mensagem de incerteza). O replay é limitado ao último ID no checkpoint, não equivale a idempotência durável nem garante exactly-once. O vínculo permanece mesmo após conclusão do filho; nova sessão é necessária para mudar domínio. Não há fan-out, fila multi-intent ou rebind automático.

## Contrato de integração
`GET /agents/{target}/readiness` deve retornar `ready: true`; depois `POST /gateway/message` com channel web, tenant_id do estado, agent_id explícito e payload. O cliente envia sanitized_input em message, session_id/session_key derivados, message_id hash de sessão e ID original, user_id e business_context filtrado (customer_key, contract_key, account_key, resource_key, interaction_key e nova session_key). Metadata contém parent_message_id e delegation_source. Não copia histórico, confirmação, transação ou metadata arbitrária. A resposta deve conter text não vazio e metadata.agent_id igual ao alvo. O cliente retorna apenas texto; eventos, protocolos estruturados e streaming não são propagados por este template. Readiness não garante que o POST terá sucesso.

## Configuração e customização
```yaml
mode: deterministic
targets:
  telecom_contas:
    description: Faturas, pagamentos, planos e serviços de telecom.
    keywords: [fatura, conta, boleto, pagamento, plano, internet, telecom, serviço]
  retail_orders:
    description: Pedidos, entrega, troca e devolução de varejo.
    keywords: [pedido, entrega, rastreio, compra, troca, devolução, garantia, varejo]
```
```yaml
default_backend: shared_backend
backends:
  shared_backend:
    url: http://127.0.0.1:8000
    default_agent_id: telecom_contas
    agent_ids: [telecom_contas, retail_orders]
    readiness_path: /ready
    domains: [telecom, retail]
    keywords: [fatura, conta, plano, pedido, entrega, troca]
```
Edite `config/orchestrator.yaml` para política; `config/backends.yaml` para catálogo; `app/orchestrator_graph.py` para nodes de negócio; `app/orchestrator.py` para contrato HTTP; `config/agents.yaml` para perfil do orquestrador; `llm_profiles.yaml` para modelo supervisor. O catálogo e a allowlist devem concordar. Cadastre novos perfis no backend subordinado, não apenas na política. Para adicionar pré/pós-processamento, registre nodes e edges no grafo, preservando guardrails e persistência; não invoque o filho antes de validar entrada. Use modo deterministic para caminhos conhecidos e hybrid somente para lacunas semânticas. Não use LLM para decidir autorização.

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

## Execução e testes desde o zero
[Tutorial completo: instalação, oito serviços, frontend e smoke test](../../../Tuning-Performance/Orchestrator_Agent/README_pt.md).

```bash
bash Tuning-Performance/Orchestrator_Agent/scripts/start.sh
python Tuning-Performance/Orchestrator_Agent/scripts/smoke.py
python -m pytest -q Tuning-Performance/Orchestrator_Agent/tests
```

Use sessões distintas para “Quero consultar minha fatura” e “Quero rastrear meu pedido”. Teste “fatura e pedido” e “Olá” em novas sessões (clarificação no modo deterministic), resposta curta na sessão vinculada, replay e indisponibilidade. Inspecione logs MCP para confirmar execução real. O mock não prova execução de ferramentas. O teste integrado não foi executado nesta revisão documental.

## Melhores práticas e limites de produção
- Autorize tenant, usuário e alvo em cada fronteira; use TLS, token de serviço, ACL e catálogo confiável. A allowlist local não substitui autorização. Não propague estado transacional pai nem confirmação para o filho.
- O MCP_GATEWAY_AGENT_ID é por processo; o laboratório compartilha identidade técnica. Para ACL por perfil use processos separados ou implemente identidade segura por chamada.
- Defina orçamento de latência ponta a ponta: o timeout HTTP de 150 s é por operação, não deadline total; readiness + POST podem exceder o timeout do canal. Configure deadline total, cancelamento e circuit breaker em produção.
- Não repita POST após timeout sem consultar estado; implemente idempotência durável, reconciliação e correlação por tenant/sessão/mensagem. O evento orchestrator.delegation registra alvo, status e IDs; não é prova de commit.
- Proteja checkpoints e dados pessoais, teste isolamento e concorrência. Para troca de domínio, agregação, streaming, confirmação distribuída ou compensação, projete contratos explícitos antes de estender o grafo.

## Referências
- [Feature 19](../../features/pt-BR/19_agent_orchestration.md)
- [Gateway](05_agent_gateway_mcp_gateway_and_auth.md)
- [Multi-agent / multiagente](16_multiagente_composicao_e_ciclo_de_vida.md)
- [Source: workflow](../../../Tuning-Performance/Orchestrator_Agent/app/orchestrator_graph.py) · [Source: client](../../../Tuning-Performance/Orchestrator_Agent/app/orchestrator.py)

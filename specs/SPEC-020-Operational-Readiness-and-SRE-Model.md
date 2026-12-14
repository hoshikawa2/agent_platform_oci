# SPEC-020 — Operational Readiness and SRE Model

## Agent Platform OCI

Version: 1.0.0


---

## Padrão de leitura

Cada SPEC está organizada para servir tanto como contrato arquitetural quanto como guia prático de adoção.

A estrutura usada é:

1. Conceito.
2. Problema que resolve.
3. Quando usar.
4. Quando não usar.
5. Arquitetura.
6. Implementação.
7. Exemplos.
8. Erros comuns.
9. Critérios de aceite.

---


# 1. Conceito

Operational Readiness define os requisitos mínimos para operar a Agent Platform OCI em produção com confiabilidade, observabilidade, capacidade de resposta a incidentes e recuperação.

# 2. Componentes operados

- Agent Gateway;
- Channel Gateway;
- Agent Runtime;
- AI Gateway;
- MCP Gateway;
- MCP Servers;
- Evaluator;
- bancos/repositórios;
- Langfuse/OTEL;
- Redis/Mongo/ADB quando usados.

# 3. Health e readiness

Endpoints mínimos:

```text
GET /health
GET /ready
GET /version
```

`/health` mantém a visão diagnóstica, enquanto `/live` responde apenas se o processo
está ativo. No backend, `/ready` verifica inicialização e presença do perfil pedido
(ou do agente padrão). No Agent Gateway, `/ready` exige inicialização concluída e ao
menos um backend apto; `/backends/{id}/readiness` informa se um destino específico
pode receber tráfego. Probes são periódicos, limitados por timeout e expiram quando
ficam obsoletos. Uma falha parcial não torna indisponíveis os demais backends.

Quando o TIA chama o agente diretamente, consulta a prontidão do próprio backend.
Quando chama o Agent Gateway, consulta a prontidão do gateway; para handoff a um
destino determinado, consulta também o estado daquele backend. O gateway filtra
destinos indisponíveis durante a decisão de roteamento.

## 3.1. Alterações no `agent_template_backend`

A implementação de referência acrescenta ao `app/main.py` um handler de startup que coleta os `agent_id` carregados pelo `AgentProfileRegistry` e marca `app.state.startup_complete`. Também expõe `GET /live` (processo ativo) e `GET /ready?agent_id=<id>` (startup concluído e perfil carregado, `200` quando pronto e `503` quando indisponível). O endpoint `/health` permanece para diagnóstico. A readiness do template não testa bancos, MCP ou LLM por padrão. O código está em [`templates/agent_template_backend/app/main.py`](../templates/agent_template_backend/app/main.py); as instruções para portar a mudança estão na especificação de uso do template.

## 3.2. Adoção em agentes já implantados

A readiness não aparece automaticamente em um agente derivado de versões anteriores. Para migrá-lo:

1. Atualizar o serviço do agente com o handler de startup e os endpoints `GET /live` e `GET /ready` do template de referência. O endpoint deve verificar inicialização e perfil carregado; adaptar a leitura ao registry usado pelo agente.
2. Manter `GET /health` para diagnóstico. Acrescentar verificações de dependências externas apenas se forem necessárias para aceitar tráfego.
3. Implantar a imagem atualizada do agente.
4. Só então alterar os probes do Kubernetes: `startupProbe` e `livenessProbe` para `/live`, `readinessProbe` para `/ready`.
5. Atualizar o Agent Gateway e sua configuração de `default_agent_id`/`agent_ids`; validar com `/agents/{agent_id}/readiness`.

O Agent Gateway não consegue tornar um backend antigo pronto se ele ainda não expuser a rota configurada. Trocar os probes antes de atualizar o serviço faz o Kubernetes receber `404` e manter o Pod fora do Service.

# 4. SLOs

| Componente | Latência | Disponibilidade |
| --- | --- | --- |
| Agent Gateway | p95 < 1s | 99.5% |
| Agent Runtime | p95 < 5s | 99.0% |
| AI Gateway | p95 < 10s | 99.0% |
| MCP Gateway | p95 < 2s | 99.0% |
| Evaluator | janela batch | execução diária |


# 5. Métricas

- requests_total;
- request_latency_ms;
- errors_total;
- active_sessions;
- llm_tokens_total;
- llm_cost_estimated;
- mcp_tool_calls_total;
- guardrail_blocks_total;
- judge_scores;
- evaluator_scores.

# 6. Dashboards

Dashboards mínimos:

- Platform Overview;
- Runtime;
- Gateway;
- AI Gateway;
- MCP Gateway;
- Guardrails;
- Evaluator;
- Cost/Usage;
- Incidents.

# 7. Alertas

| Alerta | Condição |
| --- | --- |
| HighErrorRate | 5xx acima do limite. |
| LatencySLOBreach | p95 acima do SLO. |
| LLMProviderDown | Falhas consecutivas no provider. |
| MCPTimeoutSpike | Aumento de timeout MCP. |
| GuardrailSpike | Aumento anômalo de bloqueios. |
| EvaluatorFailed | Run falhou. |


# 8. Runbooks

Runbook deve conter:

- sintoma;
- impacto;
- consultas;
- dashboards;
- logs;
- ações;
- rollback;
- escalonamento.

# 9. Incident management

Fluxo:

```mermaid
flowchart LR
    Detect[Detect] --> Triage[Triage]
    Triage --> Mitigate[Mitigate]
    Mitigate --> Recover[Recover]
    Recover --> Postmortem[Postmortem]
```

# 10. Capacidade

Avaliar:

- QPS;
- sessões simultâneas;
- tokens/minuto;
- chamadas MCP/minuto;
- latência de provider;
- uso de memória;
- storage de checkpoints.

# 11. Erros comuns

| Erro | Impacto | Correção |
| --- | --- | --- |
| Sem readiness | Tráfego antes do app estar pronto. | Implementar /ready. |
| Sem alertas MCP | Falha silenciosa. | Criar alertas por tool. |
| Sem runbook | MTTR alto. | Criar runbooks por incidente. |
| Sem custo LLM | Sem controle financeiro. | Registrar tokens/custos. |


# 12. Production readiness checklist

- [ ] Health checks ativos.
- [ ] Readiness checks ativos.
- [ ] Logs estruturados.
- [ ] Métricas exportadas.
- [ ] Traces exportados.
- [ ] Dashboards criados.
- [ ] Alertas configurados.
- [ ] Runbooks disponíveis.
- [ ] Rollback validado.
- [ ] SLOs definidos.
- [ ] Capacidade estimada.
- [ ] Incident process definido.

## Especificação relacionada

[Timeouts e resiliência](SPEC-022-Timeouts-and-Resilience.md).

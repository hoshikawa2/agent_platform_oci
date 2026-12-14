# Agent Gateway — Global Supervisor

Este serviço roteia uma mesma conversa entre vários backends de agentes independentes, todos usando o `agent_framework`.

## Papel do Gateway

```text
Frontend
  ↓
Agent Gateway / Global Supervisor
  ↓
Backend Contas | Backend Ofertas | Backend Suporte | ...
```

O Gateway não executa a lógica de negócio dos agentes. Ele decide **qual backend** deve receber a mensagem e encaminha a requisição para o endpoint `/gateway/message` do backend escolhido.

## Modos de roteamento

- `router`: usa regras, keywords e domínios do `config/backends.yaml`.
- `supervisor`: usa LLM para escolher o backend.
- `hybrid`: mantém o backend ativo quando a mensagem parece continuação; usa regras; chama LLM em ambiguidade.

## Como subir localmente

```bash
cd agent_gateway
cp .env.example .env
export PYTHONPATH=../agent_framework/src:.
uvicorn app.main:app --host 0.0.0.0 --port 8010 --reload
```

Suba seus backends nas portas definidas em `config/backends.yaml`.

## Readiness dos agentes

Cada backend nativo deve expor `GET /ready`. O gateway consulta esse endpoint em
intervalos configuráveis e mantém um estado recente por backend. O TIA pode usar
`GET /ready` para saber se o gateway consegue encaminhar tráfego,
`GET /backends/{backend_id}/readiness` para consultar um destino específico e
`GET /backends/readiness` para obter o panorama dos destinos.

Defina `default_agent_id` em cada entrada de `config/backends.yaml` para que o
probe periódico do gateway confirme o perfil padrão daquele backend. Quando o TIA
precisar consultar outro perfil, pode usar `GET /agents/{agent_id}/readiness`; o
gateway resolve o backend internamente. A rota explícita
`GET /backends/{backend_id}/readiness?agent_id={agent_id}` também permanece disponível.
O gateway lista os agentes registrados em `GET /agents`.

`backend_id` identifica o serviço registrado no gateway; `agent_id` identifica um
perfil carregado dentro do runtime desse serviço. Os valores podem ser diferentes
porque um backend pode hospedar vários perfis. `default_agent_id` registra o perfil
padrão e `agent_ids` lista perfis adicionais. IDs duplicados em backends diferentes
são rejeitados como ambíguos. Por exemplo, `contas` pode ter
`default_agent_id: telecom_contas`; o TIA então consulta `/agents/telecom_contas/readiness`
sem informar `backend_id`.

O roteador considera apenas backends prontos. Uma requisição que força um backend
indisponível recebe `503 BACKEND_NOT_READY`; se nenhum backend estiver pronto,
o gateway responde `503 NO_READY_BACKENDS`. A falha de um backend não remove o
gateway do serviço enquanto houver outro destino apto.

`/health` preserva o diagnóstico existente. `/live` verifica somente o processo;
`/ready` verifica a capacidade de encaminhar para pelo menos um backend.

O TIA pode consultar diretamente o agente ou o gateway:

```bash
# TIA chama o agente POV diretamente
curl -i 'http://agent-pov:8000/ready?agent_id=pov'

# TIA usa o Agent Gateway e consulta o serviço ou um destino específico
curl -i http://agent-gateway:8010/ready
curl -i 'http://agent-gateway:8010/agents/pov/readiness'

# Envia mensagem ao agente lógico; o gateway resolve o backend
curl -X POST http://agent-gateway:8010/gateway/message \
  -H 'content-type: application/json' \
  -d '{"channel":"web","agent_id":"pov","payload":{"text":"Olá","session_id":"s1"}}'
```

O endpoint do agente confirma que o runtime terminou a inicialização e que o
perfil solicitado está carregado. Para encaminhar uma mensagem a um agente
específico através do gateway, envie apenas `agent_id` em `POST /gateway/message`;
o gateway resolve o backend pelo catálogo interno. `backend_id` pode ser enviado
como override explícito.
Dependências externas obrigatórias para um agente específico devem ser
acrescentadas às verificações desse perfil.

## Configuração para implantação

O monitor inicia automaticamente no ciclo de vida do Agent Gateway. Antes de subir o gateway:

1. Implante cada backend com os endpoints `/live` e `/ready` do template atualizado.
2. Em `config/backends.yaml`, ajuste `url` para a URL alcançável a partir do gateway, configure `default_agent_id`, liste perfis adicionais em `agent_ids` e, opcionalmente, ajuste `readiness_path` (default `/ready`) e `readiness_timeout_seconds` (default `3.0`).
3. Ajuste, se necessário, no `.env` do gateway:

```dotenv
BACKEND_READINESS_INTERVAL_SECONDS=5
BACKEND_READINESS_MAX_STALENESS_SECONDS=15
```

Os dois valores acima já são os defaults; configure-os somente para alterar frequência e tolerância a sondagens vencidas.

4. No Kubernetes, use `/live` em `startupProbe` e `livenessProbe`, e `/ready` em `readinessProbe`. Os manifests de referência do framework já estão atualizados; adapte manifests próprios.
5. Configure acesso de rede do gateway aos backends e do TIA ao gateway ou agente. Se autenticação do Agent Gateway estiver habilitada, as rotas `/agents/...` exigem autenticação, salvo liberação explícita na política.

Para backends A2A sem `readiness_path`, a sondagem usa o Agent Card como fallback de alcance. Isso não confirma readiness de um perfil de agente.

## Teste de rota

```bash
curl -X POST http://localhost:8010/debug/route \
  -H 'content-type: application/json' \
  -d '{"channel":"web","payload":{"text":"Minha fatura veio alta","session_id":"s1"}}'
```

## Enviar mensagem

```bash
curl -X POST http://localhost:8010/gateway/message \
  -H 'content-type: application/json' \
  -d '{"channel":"web","payload":{"text":"Minha fatura veio alta","session_id":"s1"}}'
```

## Handoff entre backends

Um backend pode solicitar troca retornando no `metadata`:

```json
{
  "metadata": {
    "handover_backend": "ofertas"
  }
}
```

O Gateway chamará automaticamente o novo backend.

## IC/NOC

O Gateway emite eventos de observabilidade:

- `IC.GLOBAL_GATEWAY_RECEIVED`
- `IC.GLOBAL_BACKEND_SELECTED`
- `IC.GLOBAL_BACKEND_HANDOVER`
- `IC.GLOBAL_GATEWAY_COMPLETED`
- `NOC.005` em falhas
- `NOC.006` em conclusão HTTP

## A2A opcional

A fachada A2A 1.0, a compatibilidade 0.3 e o catálogo misto de backends são
explicados em [Integração A2A](../../docs/A2A_IMPLEMENTACAO.md).
A ativação é opcional (`ENABLE_A2A=false` por padrão).

A fachada também oferece [Tasks A2A assíncronas e streaming](../../docs/A2A_ASSINCRONO.md),
com envio imediato, consulta, reconexão e cancelamento. O template de backend
pode publicar o mesmo protocolo diretamente.

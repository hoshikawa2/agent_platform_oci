# Orchestrator Agent Template

[Portuguese guide — full zero-to-running commands](README_pt.md)

A business orchestrator is a specialized instance of the canonical `agent_template_backend`, not a replacement for the Global Supervisor. The Channel Gateway forwards normalized requests to the orchestrator; its LangGraph selects an allowed child and invokes the existing Agent Gateway native HTTP API. The gateway resolves the actual backend and checks readiness. Child agents retain their own local workflow and MCP integrations.

![Architecture](diagrams/architecture.svg)

## Quick start (Linux/macOS/WSL, Python 3.11+)
From repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e libs/agent_framework
python -m pip install -r templates/agent_template_backend/requirements.txt -r apps/agent_gateway/requirements.txt -r apps/channel_gateway/requirements.txt -r apps/mcp_gateway/requirements.txt -r mcp/servers/telecom_mcp_server/requirements.txt -r mcp/servers/retail_mcp_server/requirements.txt
bash Tuning-Performance/Orchestrator_Agent/scripts/start.sh
```

Open http://127.0.0.1:8080; backend URL `http://127.0.0.1:7000`, agent `orchestrator`, SSE off. Start order: Telecom MCP 8100, Retail MCP 8200, MCP Gateway 8300, shared backend 8000 (both profiles), Agent Gateway 8010, Orchestrator 8003, Channel Gateway 7000, frontend 8080. See the [manual per-terminal commands and curl examples](README_pt.md#3-inicialização-manual-um-terminal-por-processo).

```bash
python Tuning-Performance/Orchestrator_Agent/scripts/smoke.py
python -m pytest -q Tuning-Performance/Orchestrator_Agent/tests
```

Use a new session for each domain. Try `Quero consultar minha fatura`, `Quero rastrear meu pedido`, and `Olá`. A session remains bound to its child; automatic cross-domain switching and parallel delegation are not implemented. `ENABLE_MCP_TOOLS=false` before start runs a minimal delegation-only lab. Default MCP servers are local HTTP simulators, not production integrations.

Customize `config/orchestrator.yaml` (allowlist, deterministic/hybrid policy), `config/backends.yaml` (registry), `app/orchestrator_graph.py` (workflow) and `app/orchestrator.py` (client). The orchestrator is a ready-to-run ASGI template; no preparation or runtime copies are required. The original backend runs once. Configure real LLM profiles and credentials separately for semantic routing. The frontend uses native HTTP through Channel Gateway proxy mode; A2A ingress is not included in this example.

Best practices: explicit target IDs, readiness checks, isolated child sessions, limited context, no automatic POST retry, durable state and reconciliation for production, service authentication and TLS. This local lab uses volatile memory and disables transactional workflows; it does not implement distributed transaction safety or the full Alexandria specification.

## Shared backend and manual startup

The original backend loads both profiles in one process. From the repository root, using your existing environment file (if present):

```bash
(cd templates/agent_template_backend && python -m uvicorn app.main:app --env-file ../../.env --port 8000)
```

Use this instead of T4, not in addition to it. `--app-dir` does not change working directory; relative config paths must resolve correctly. For the complete mock lab, use the manual commands below. The MCP router uses a process-wide identity (`MCP_GATEWAY_AGENT_ID`); the demo sets `orchestrator_demo_backend` and the sample MCP Gateway tools have empty agent allowlists. This is not per-profile authorization. Production with distinct ACLs requires separate processes or secure per-call identity propagation. No core changes are required for this lab.

```bash
source .venv/bin/activate
```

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
# T4 — original backend: both profiles, one process
(cd templates/agent_template_backend && MCP_GATEWAY_AGENT_ID=orchestrator_demo_backend python -m uvicorn app.main:app --host 127.0.0.1 --port 8000)
```
```bash
# T5 — Agent Gateway
cd "$ROOT/apps/agent_gateway"
BACKENDS_CONFIG_PATH="$D/config/backends.yaml" GLOBAL_ROUTING_MODE=router \
python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```
```bash
# T6 — Orchestrator Agent (specialized backend)
cd "$D"
ENABLE_MCP_TOOLS=false MCP_GATEWAY_ENABLED=false AGENT_GATEWAY_URL=http://127.0.0.1:8010 \
ORCHESTRATOR_TIMEOUT_SECONDS=150 python -m uvicorn app.main:app --host 127.0.0.1 --port 8003
```
```bash
# T7 — Channel Gateway (frontend sends normalized GatewayRequest)
cd "$ROOT/apps/channel_gateway"
AGENT_FRAMEWORK_BASE_URL=http://127.0.0.1:8003 DEFAULT_AGENT_ID=orchestrator \
CHANNEL_GATEWAY_RUNTIME_MODE=proxy REQUEST_TIMEOUT_SECONDS=180 \
CORS_ORIGINS=http://127.0.0.1:8080,http://localhost:8080 \
python -m uvicorn app.main:app --host 127.0.0.1 --port 7000
```
```bash
# T8 — agent_frontend (static native frontend variant)
cd "$D/frontend"
python -m http.server 8080 --bind 127.0.0.1
```


## Official documentation
- [Developer 17](../../docs/developer/en/17_agent_orchestration.md)
- [Feature 19](../../docs/features/en/19_agent_orchestration.md)

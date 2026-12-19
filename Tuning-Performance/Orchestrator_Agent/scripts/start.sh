#!/usr/bin/env bash
set -euo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
mkdir -p "$HERE/.run"
source "$HERE/scripts/demo-env.sh"
pids=()
trap 'for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done; wait || true' EXIT
trap 'exit 130' INT TERM
launch(){ local dir=$1 port=$2 module=$3; shift 3; (cd "$dir"; exec env "$@" python -m uvicorn "$module" --host 127.0.0.1 --port "$port") > "$HERE/.run/$port.log" 2>&1 & pids+=("$!"); }
wait_http(){ python - "$1" <<'PY'
import sys,time,httpx
for _ in range(90):
    try:
        if httpx.get(sys.argv[1],timeout=2).is_success: break
    except httpx.HTTPError: pass
    time.sleep(1)
else: raise SystemExit('Not ready: '+sys.argv[1])
PY
}
if [[ $ENABLE_MCP_TOOLS == true ]]; then
 launch "$ROOT/mcp/servers/telecom_mcp_server" 8100 main:app
 launch "$ROOT/mcp/servers/retail_mcp_server" 8200 main:app
 wait_http http://127.0.0.1:8100/health; wait_http http://127.0.0.1:8200/health
 launch "$ROOT/apps/mcp_gateway" 8300 app.main:app
 wait_http http://127.0.0.1:8300/health
fi
launch "$ROOT/templates/agent_template_backend" 8000 app.main:app MCP_GATEWAY_AGENT_ID=orchestrator_demo_backend
wait_http "http://127.0.0.1:8000/ready?agent_id=telecom_contas"; wait_http "http://127.0.0.1:8000/ready?agent_id=retail_orders"
launch "$ROOT/apps/agent_gateway" 8010 app.main:app BACKENDS_CONFIG_PATH="$HERE/config/backends.yaml" GLOBAL_ROUTING_MODE=router
wait_http http://127.0.0.1:8010/ready
launch "$HERE" 8003 app.main:app ENABLE_MCP_TOOLS=false MCP_GATEWAY_ENABLED=false AGENT_GATEWAY_URL=http://127.0.0.1:8010 ORCHESTRATOR_TIMEOUT_SECONDS=150
wait_http http://127.0.0.1:8003/ready
launch "$ROOT/apps/channel_gateway" 7000 app.main:app AGENT_FRAMEWORK_BASE_URL=http://127.0.0.1:8003 DEFAULT_AGENT_ID=orchestrator CHANNEL_GATEWAY_RUNTIME_MODE=proxy REQUEST_TIMEOUT_SECONDS=180 CORS_ORIGINS=http://127.0.0.1:8080,http://localhost:8080
wait_http http://127.0.0.1:7000/health
(cd "$HERE/frontend"; exec python -m http.server 8080 --bind 127.0.0.1) > "$HERE/.run/8080.log" 2>&1 & pids+=("$!")
printf 'Frontend: http://127.0.0.1:8080 | Logs: %s/.run/*.log\n' "$HERE"
wait -n

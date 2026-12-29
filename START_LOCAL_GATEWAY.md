# Subida local completa: Agent Gateway + templates

Esta e a sequencia recomendada para testar os templates. O frontend deve chamar o Agent Gateway (`8010`); o gateway encaminha para o backend (`8000`). O `CognitiveRouter` executa dentro do backend selecionado.

## 1. Framework

```bash
export REPO_ROOT=/mnt/c/Asus_Projects/Cognitive_Router/agent_platform_oci
cd "$REPO_ROOT"
python -m pip install -e ./libs/agent_framework
```

## 2. Backend

Escolha um dos templates:

```bash
# bounded/controlado
cd "$REPO_ROOT/Tuning-Performance/Cognitive_Router/agent_template_backend"

# ou dinamico
cd "$REPO_ROOT/Tuning-Performance/Cognitive_Router_Dynamic/agent_template_backend"
```

Instale dependencias e suba na porta `8000`:

```bash
python -m pip install -r requirements.txt
export PYTHONPATH="$REPO_ROOT/libs/agent_framework/src:$(pwd)"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Valide em outro terminal:

```bash
curl http://localhost:8000/live
curl http://localhost:8000/ready
curl http://localhost:8000/health
```

## 3. Agent Gateway

```bash
cd "$REPO_ROOT/apps/agent_gateway"
cp .env.example .env
export PYTHONPATH="$REPO_ROOT/libs/agent_framework/src:$REPO_ROOT/apps/agent_gateway"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8010 --reload
```

Valide:

```bash
curl http://localhost:8010/ready
curl http://localhost:8010/backends/readiness
```

O `config/backends.yaml` aponta `contas` para `http://localhost:8000`. Os destinos `ofertas` e `suporte` somente ficam prontos quando seus respectivos backends também forem iniciados.

## 4. Frontend

Cada template possui uma copia do frontend em `frontend/`. Em outro terminal:

```bash
cd "$REPO_ROOT/Tuning-Performance/Cognitive_Router/agent_template_backend/frontend"
# ou use o frontend do template dinamico
cd "$REPO_ROOT/Tuning-Performance/Cognitive_Router_Dynamic/agent_template_backend/frontend"
python -m http.server 5173
```

Abra `http://localhost:5173` e configure:

- Backend URL: `http://localhost:8010`
- Modo: `Enterprise / Cognitive` para roteamento global
- Nova sessao com prefixo `global:`
- SSE habilitado, quando desejado

Use `Fixed / Agent` somente para comparar o comportamento legado. Nao use `http://localhost:8000` no frontend quando quiser validar o Agent Gateway.

## 5. Evidencias esperadas

No gateway: `GLOBAL_BACKEND_SELECTED`.

No backend: `router.cognitive.plan`, `router.cognitive.execution` e `IC.ROUTE_SELECTED`.

No template dinamico, o health/log deve indicar `execution_mode=dynamic`. No template controlado, o fluxo permanece bounded/explicitamente permitido.

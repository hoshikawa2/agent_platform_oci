from fastapi import FastAPI
from pydantic import BaseModel
from typing import Any
try:  # supports both `uvicorn main:app` and package imports
    from . import saga_services
except ImportError:  # pragma: no cover - selected by the documented Docker command
    import saga_services

app = FastAPI(title="Retail MCP Server Example")

class ToolCall(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = {}

TOOLS = {
    "consultar_pedido": {
        "description": "Consulta pedido de varejo por order_id; customer_id é contexto opcional.",
        "input_schema": {"order_id": "string", "customer_id": "string"},
    },
    "consultar_entrega": {
        "description": "Consulta entrega e rastreamento do pedido.",
        "input_schema": {"order_id": "string"},
    },
    "validar_cancelamento_pedido": {
        "description": "Pre-valida se o pedido pode ser cancelado, sem efeitos colaterais.",
        "input_schema": {"order_id": "string", "target_tool": "string"},
    },
    "cancelar_pedido": {
        "description": "Simula o cancelamento de um pedido de varejo.",
        "input_schema": {"order_id": "string"},
    },
    "solicitar_troca": {
        "description": "Simula abertura de solicitação de troca.",
        "input_schema": {"order_id": "string", "reason": "string"},
    },
    "solicitar_devolucao": {
        "description": "Simula abertura de solicitação de devolução.",
        "input_schema": {"order_id": "string", "reason": "string"},
    },
    "reserve_inventory": {"description": "Reserves checkout inventory idempotently.", "input_schema": {"cart_id": "string", "idempotency_key": "string"}},
    "release_inventory": {"description": "Releases a prior inventory reservation (Saga compensation).", "input_schema": {"reservation_id": "string", "idempotency_key": "string"}},
    "charge_payment": {"description": "Charges a checkout payment idempotently.", "input_schema": {"cart_id": "string", "amount": "number", "idempotency_key": "string"}},
    "refund_payment": {"description": "Refunds a prior payment (Saga compensation).", "input_schema": {"payment_id": "string", "idempotency_key": "string"}},
    "validate_checkout": {"description": "Performs final read-only checkout validation; can simulate rejection.", "input_schema": {"cart_id": "string", "simulate_rejection": "boolean"}},
}

@app.get("/health")
async def health():
    return {"status": "ok", "server": "retail_mcp_server"}


@app.get("/.well-known/mcp-server.json")
async def well_known_manifest():
    return {"server_id": "retail", "protocol": "legacy_http", "invoke_endpoint": "/tools/call", "tools": [{"name": name, **cfg} for name, cfg in TOOLS.items()]}

@app.get("/manifest")
async def manifest():
    return await well_known_manifest()

@app.get("/mcp/tools")
async def tools_catalog():
    return {"tools": [{"name": name, **cfg} for name, cfg in TOOLS.items()]}

@app.get("/mcp/tools/list")
async def list_tools():
    return {"tools": [{"name": name, **cfg} for name, cfg in TOOLS.items()]}

@app.post("/mcp/tools/call")
async def call_tool(call: ToolCall):
    name = call.tool_name
    args = call.arguments or {}
    if name not in TOOLS:
        return {"ok": False, "error": f"Tool não encontrada: {name}"}

    # Dados mock não podem resolver parâmetros ausentes em nome do agente.
    required = {
        "consultar_pedido": ("order_id",),
        "consultar_entrega": ("order_id",),
        "validar_cancelamento_pedido": ("order_id",),
        "cancelar_pedido": ("order_id",),
        "solicitar_troca": ("order_id", "reason"),
        "solicitar_devolucao": ("order_id", "reason"),
    }
    missing = [
        field for field in required.get(name, ())
        if not isinstance(args.get(field), str) or not args[field].strip()
    ]
    if missing:
        return {
            "ok": False,
            "error": "Informe os parâmetros obrigatórios: " + ", ".join(missing),
            "metadata": {
                "server": "retail", "tool": name,
                "error_code": "MISSING_REQUIRED_PARAMETERS",
                "missing_parameters": missing,
            },
        }

    if name == "consultar_pedido":
        result = {
            "order_id": args["order_id"],
            "customer_id": args.get("customer_id"),
            "status": "ENTREGUE" if str(args.get("order_id") or "").upper() in {"123", "PED-ENTREGUE"} else "EM_TRANSPORTE",
            "valor_total": 349.90,
            "itens": [
                {"sku": "LIV-001", "descricao": "Livro de Arquitetura de IA", "quantidade": 1, "valor": 199.90},
                {"sku": "CAB-USB", "descricao": "Cabo USB-C", "quantidade": 1, "valor": 150.00},
            ],
        }
    elif name == "consultar_entrega":
        result = {
            "order_id": args["order_id"],
            "transportadora": "Entrega Express",
            "codigo_rastreio": "BR123456789",
            "previsao_entrega": "2026-06-03",
            "eventos": [
                {"data": "2026-05-28", "descricao": "Pedido coletado"},
                {"data": "2026-05-29", "descricao": "Em trânsito para o centro de distribuição"},
            ],
        }
    elif name == "validar_cancelamento_pedido":
        order_id = str(args["order_id"]).upper()
        if order_id in {"123", "PED-ENTREGUE"}:
            result = {
                "eligible": False,
                "status": "NOT_ELIGIBLE",
                "order_id": order_id,
                "reason": "Pedido já entregue não pode ser cancelado por esta operação.",
                "metadata": {"side_effect_free": True},
            }
        else:
            result = {
                "eligible": True,
                "status": "ELIGIBLE",
                "order_id": order_id,
                "metadata": {"side_effect_free": True},
            }
    elif name == "cancelar_pedido":
        result = {
            "protocolo": "CANCEL-2026-001",
            "order_id": args["order_id"],
            "status": "CANCELAMENTO_SOLICITADO",
            "orientacao": "Cancelamento registrado para processamento.",
        }
    elif name == "solicitar_troca":
        result = {
            "protocolo": "TROCA-2026-001",
            "order_id": args["order_id"],
            "status": "ABERTO",
            "orientacao": "Aguarde instruções de postagem no e-mail cadastrado.",
        }
    elif name == "solicitar_devolucao":
        result = {
            "protocolo": "DEV-2026-001",
            "order_id": args["order_id"],
            "status": "ABERTO",
            "orientacao": "Solicitação registrada para análise conforme política de devolução.",
        }
    elif name == "reserve_inventory":
        result = saga_services.reserve_inventory(str(args["cart_id"]), str(args["idempotency_key"]))
    elif name == "release_inventory":
        result = saga_services.release_inventory(str(args["reservation_id"]), str(args["idempotency_key"]))
    elif name == "charge_payment":
        result = saga_services.charge_payment(str(args["cart_id"]), float(args["amount"]), str(args["idempotency_key"]))
    elif name == "refund_payment":
        result = saga_services.refund_payment(str(args["payment_id"]), str(args["idempotency_key"]))
    elif name == "validate_checkout":
        try:
            result = saga_services.validate_checkout(str(args["cart_id"]), bool(args.get("simulate_rejection", False)))
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "metadata": {"server": "retail", "tool": name}}
    else:
        result = {}

    return {"ok": True, "result": result, "metadata": {"server": "retail", "tool": name}}

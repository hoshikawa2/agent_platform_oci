from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP
try:  # supports both direct execution and package imports
    from . import saga_services
except ImportError:  # pragma: no cover
    import saga_services

mcp = FastMCP("retail_mcp_server")


def _required_text(value: str | None, field: str) -> str:
    """A missing argument is a tool error, never a simulated identifier."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("MISSING_REQUIRED_PARAMETERS: " + field)
    return value


@mcp.tool()
def consultar_pedido(customer_id: str | None = None, order_id: str | None = None) -> dict[str, Any]:
    """Consulta dados resumidos de um pedido."""
    order_id = _required_text(order_id, "order_id")
    return {
        "customer_id": customer_id,
        "order_id": order_id,
        "status": "ENTREGUE" if str(order_id or "").upper() in {"123", "PED-ENTREGUE"} else "EM_TRANSPORTE",
        "valor_total": 399.90,
        "itens": [{"sku": "SKU-001", "nome": "Produto exemplo", "quantidade": 1}],
    }


@mcp.tool()
def consultar_entrega(order_id: str | None = None) -> dict[str, Any]:
    """Consulta rastreio e previsão de entrega."""
    order_id = _required_text(order_id, "order_id")
    return {
        "order_id": order_id,
        "transportadora": "Entrega Express",
        "previsao": "2026-06-20",
        "status": "EM_ROTA",
    }


@mcp.tool()
def cancelar_pedido(order_id: str | None = None) -> dict[str, Any]:
    """Solicita o cancelamento de um pedido de varejo."""
    order_id = _required_text(order_id, "order_id")
    return {
        "order_id": order_id,
        "protocolo": "CANCEL-123456",
        "status": "CANCELAMENTO_SOLICITADO",
    }


@mcp.tool()
def solicitar_troca(order_id: str | None = None, reason: str | None = None) -> dict[str, Any]:
    """Abre solicitação de troca para um pedido."""
    order_id = _required_text(order_id, "order_id")
    reason = _required_text(reason, "reason")
    return {
        "order_id": order_id,
        "protocolo": "TROCA-123456",
        "reason": reason,
        "status": "ABERTA",
    }


@mcp.tool()
def solicitar_devolucao(order_id: str | None = None, reason: str | None = None) -> dict[str, Any]:
    """Abre solicitação de devolução para um pedido."""
    order_id = _required_text(order_id, "order_id")
    reason = _required_text(reason, "reason")
    return {
        "order_id": order_id,
        "protocolo": "DEV-123456",
        "reason": reason,
        "status": "ABERTA",
    }


@mcp.tool()
def reserve_inventory(cart_id: str, idempotency_key: str) -> dict[str, Any]:
    """Reserves checkout inventory idempotently."""
    return saga_services.reserve_inventory(cart_id, idempotency_key)


@mcp.tool()
def release_inventory(reservation_id: str, idempotency_key: str) -> dict[str, Any]:
    """Releases a prior inventory reservation as Saga compensation."""
    return saga_services.release_inventory(reservation_id, idempotency_key)


@mcp.tool()
def charge_payment(cart_id: str, amount: float, idempotency_key: str) -> dict[str, Any]:
    """Charges checkout payment idempotently."""
    return saga_services.charge_payment(cart_id, amount, idempotency_key)


@mcp.tool()
def refund_payment(payment_id: str, idempotency_key: str) -> dict[str, Any]:
    """Refunds a prior payment as Saga compensation."""
    return saga_services.refund_payment(payment_id, idempotency_key)


@mcp.tool()
def validate_checkout(cart_id: str, simulate_rejection: bool = False) -> dict[str, Any]:
    """Performs final checkout validation; rejection is useful for Saga demos."""
    return saga_services.validate_checkout(cart_id, simulate_rejection)


if __name__ == "__main__":
    mcp.settings.host = "0.0.0.0"
    mcp.settings.port = 8002

    mcp.run(transport="streamable-http")

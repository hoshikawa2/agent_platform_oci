"""In-memory demo services used by the executable checkout Saga example.

Production services should persist idempotency keys and business state durably.
"""
from __future__ import annotations

import hashlib
from typing import Any

_reservations: dict[str, dict[str, Any]] = {}
_payments: dict[str, dict[str, Any]] = {}


def _stable_id(prefix: str, key: str) -> str:
    suffix = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12].upper()
    return f"{prefix}-{suffix}"


def reserve_inventory(cart_id: str, idempotency_key: str) -> dict[str, Any]:
    reservation_id = _stable_id("RES", idempotency_key)
    _reservations.setdefault(reservation_id, {"cart_id": cart_id, "status": "RESERVED"})
    return {"reservation_id": reservation_id, **_reservations[reservation_id]}


def release_inventory(reservation_id: str, idempotency_key: str) -> dict[str, Any]:
    item = _reservations.get(reservation_id)
    if item:
        item["status"] = "RELEASED"
    return {"reservation_id": reservation_id, "status": item["status"] if item else "ALREADY_ABSENT", "idempotency_key": idempotency_key}


def charge_payment(cart_id: str, amount: float, idempotency_key: str) -> dict[str, Any]:
    payment_id = _stable_id("PAY", idempotency_key)
    _payments.setdefault(payment_id, {"cart_id": cart_id, "amount": amount, "status": "CHARGED"})
    return {"payment_id": payment_id, **_payments[payment_id]}


def refund_payment(payment_id: str, idempotency_key: str) -> dict[str, Any]:
    item = _payments.get(payment_id)
    if item:
        item["status"] = "REFUNDED"
    return {"payment_id": payment_id, "status": item["status"] if item else "ALREADY_ABSENT", "idempotency_key": idempotency_key}


def validate_checkout(cart_id: str, simulate_rejection: bool = False) -> dict[str, Any]:
    # Deterministic fault injection for the demo MCP: use a fresh cart ID ending
    # in ``-FORCE-FAIL`` to exercise Saga compensation without relying on the
    # conversational layer to extract the optional boolean argument.
    if simulate_rejection or cart_id.upper().endswith("-FORCE-FAIL"):
        raise ValueError(f"Checkout {cart_id} rejected by the demo final validation")
    return {"cart_id": cart_id, "eligible": True, "status": "CHECKOUT_VALIDATED"}

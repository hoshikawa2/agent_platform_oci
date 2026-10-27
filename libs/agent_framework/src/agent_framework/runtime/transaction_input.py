from __future__ import annotations

from agent_framework.localization import lookup, message

from agent_framework.localization import confirmation_decision

import re
from typing import Any


def extract_action_arguments(text: str) -> dict[str, Any]:
    """Extrai entidades explicitamente informadas em ações transacionais.

    É usada tanto pelo runtime quanto pelo probe de precedência do router. Não
    transforma a mensagem inteira em motivo: só captura valores explicitamente
    identificáveis no turno atual.
    """
    raw = text or ""
    args: dict[str, Any] = {}
    match = re.search(
        lookup("legacy_extraction.order_patterns")[0],
        raw,
        flags=re.IGNORECASE,
    )
    if match:
        args["order_id"] = match.group(1)

    reason_match = re.search(
        lookup("legacy_extraction.reason_patterns")[0],
        raw,
        flags=re.IGNORECASE,
    )
    if reason_match:
        reason = reason_match.group(1).strip(" .,:;-")
        if not reason:
            matched_phrase = reason_match.group(0).strip(" .,:;-")
            if re.search(lookup("legacy_extraction.regret_patterns")[0], matched_phrase, flags=re.IGNORECASE):
                reason = message("transaction.regret")
        if reason:
            args["reason"] = reason
    return args

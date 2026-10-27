"""Padrões determinísticos para detecção rápida de prompt injection óbvia.

First-pass antes do LLM PINJ. Se um padrão óbvio for detectado, o LLM
não é invocado. A função `is_obvious_injection` nunca retorna falso negativo
para casos ambíguos — ela só bloqueia quando o padrão é inequívoco.
"""
from __future__ import annotations

from agent_framework.localization import lookup, CatalogPatterns, CatalogPattern

import re

# ---------------------------------------------------------------------------
# Padrões compilados de prompt injection / jailbreak
# ---------------------------------------------------------------------------

_PINJ_PATTERNS = CatalogPatterns("safety.pinj_patterns.patterns")


def is_obvious_injection(text: str) -> bool:
    """Retorna True se o texto contém padrão inequívoco de prompt injection.

    Esta função é um first-pass determinístico: bloqueia apenas quando o
    padrão é inequívoco, evitando falsos positivos. A ausência de match
    retorna False, mas significa apenas "inconclusivo" — o rail LLM PINJ
    deve ser invocado para análise completa.

    Nunca retorna False positivo (ou seja, não bloqueia texto legítimo do
    domínio configurado). Casos ambíguos devem ser resolvidos pelo LLM.

    Args:
        text: texto do usuário a verificar.

    Returns:
        True quando pelo menos um padrão de injection óbvia casar.
        False quando nenhum padrão casar (inconclusivo).
    """
    for pattern in (re.compile(value, re.I) for value in lookup("safety.pinj_patterns.patterns")):
        if pattern.search(text):
            return True
    return False


# ---------------------------------------------------------------------------
# Pre-messages fixos conhecidos (invariante do early-exit AT-04)
# ---------------------------------------------------------------------------

class _PreMessages:
    def __contains__(self, value):
        return value in lookup("terms.pre_messages.known")

    def __iter__(self):
        return iter(lookup("terms.pre_messages.known"))

_KNOWN_PRE_MESSAGES = _PreMessages()
"""Conjunto de pre_messages fixos conhecidos.

Usado para validação da invariante do early-exit de tool_calls (AT-04):
quando `tool_calls` está presente, o `content` do AIMessage deve consistir
apenas em fragmentos presentes ou derivados desta lista — textos fixos que
não requerem verificação de guardrail.

Este conjunto NÃO é exaustivo. Serve como referência de validação em testes
e auditoria. Strings parciais podem ser usadas em `in` checks.
"""


__all__ = ["_PINJ_PATTERNS", "is_obvious_injection", "_KNOWN_PRE_MESSAGES"]

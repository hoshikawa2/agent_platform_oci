"""Blocklist determinística para casos óbvios de Out-of-Scope.

Fast-path antes do LLM OOS. Retorna True apenas para casos inequívocos.
Nunca retorna False positivo — apenas bloqueia se absolutamente certo.
A ausência de match retorna None (inconclusivo → enviar ao LLM).
"""
from __future__ import annotations

from agent_framework.localization import lookup, CatalogPatterns, CatalogPattern

import re

# ---------------------------------------------------------------------------
# Padrões de operadoras concorrentes com contexto de cancelamento/reclamação
# ---------------------------------------------------------------------------
# Só bloqueia quando há contexto claro de problema/pedido em outra operadora,
# não apenas menção de nome (ex.: "minha filha usa Vivo" não é OOS).

_COMPETITOR_PATTERNS = CatalogPatterns("safety.competitor_patterns.patterns")

# ---------------------------------------------------------------------------
# Padrões políticos claramente fora do contexto de atendimento do domínio
# ---------------------------------------------------------------------------
# Apenas combina quando há intenção de discussão política explícita, não
# quando a palavra aparece em contexto neutro (ex.: "acordo governamental").

_POLITICAL_PATTERNS = CatalogPatterns("safety.political_patterns.patterns")


def is_obvious_oos(text: str) -> bool | None:
    """Retorna True se o texto é claramente Out-of-Scope; None se inconclusivo.

    Esta função é um fast-path determinístico para casos óbvios. Nunca
    retorna False — a decisão "in-scope" é exclusiva do rail LLM OOS.

    Regra de uso:
        result = is_obvious_oos(text)
        if result is True:
            # bloquear sem chamar LLM
        else:
            # enviar ao LLM OOS para decisão

    Args:
        text: texto do usuário a verificar.

    Returns:
        True quando o texto é inequivocamente OOS (concorrente com contexto
        de cancelamento/reclamação, ou discussão política explícita).
        None quando inconclusivo — o LLM deve decidir.
    """
    for pattern in (re.compile(value, re.I) for value in lookup("safety.competitor_patterns.patterns")):
        if pattern.search(text):
            return True
    for pattern in (re.compile(value, re.I) for value in lookup("safety.political_patterns.patterns")):
        if pattern.search(text):
            return True
    return None


__all__ = [
    "_COMPETITOR_PATTERNS",
    "_POLITICAL_PATTERNS",
    "is_obvious_oos",
]

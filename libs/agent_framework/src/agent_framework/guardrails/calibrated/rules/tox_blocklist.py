from agent_framework.localization import lookup, CatalogPatterns, CatalogPattern
"""Blocklist determinística para toxicidade óbvia em PT-BR.

Fast-path para ToxRail. Captura apenas casos inequívocos de ofensa,
xingamento ou ameaça direta. Casos ambíguos (sarcasmo, frustração,
gírias) passam para o LLM.
"""
import re

_EXPLICIT_TERMS = CatalogPattern("safety.explicit_terms.patterns")

_THREAT_PATTERNS = CatalogPattern("safety.threat_patterns.patterns")


def is_obvious_toxic(text: str) -> bool:
    """Retorna True apenas para toxicidade inequívoca. Casos ambíguos → False (LLM decide)."""
    return bool(any(re.search(value, text, re.I) for value in lookup("safety.explicit_terms.patterns")) or any(re.search(value, text, re.I) for value in lookup("safety.threat_patterns.patterns")))


__all__ = ["is_obvious_toxic"]

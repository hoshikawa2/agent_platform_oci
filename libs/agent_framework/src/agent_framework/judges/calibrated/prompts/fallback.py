"""Prompt do judge FALLBACK: reescreve quando um judge bloqueia.

Estrutura espelhada ao `agent_framework/guardrails/calibrated/prompts/fallback.py`,
acrescentando os códigos específicos dos judges (ALUC, RQLT, VCTN, CSI).
Reusa `format_context_block` do pacote de guardrails para evitar duplicação.
"""
from __future__ import annotations

from agent_framework.localization import CatalogMapping, lookup

from agent_framework.guardrails.calibrated.prompts._context import format_context_block


_REWRITE_INSTRUCTIONS_BY_CODE = CatalogMapping("prompts.judge_rewrite")


def _rewrite_instruction(code: str | None) -> str:
    if not code:
        return (
            "Reescreva o texto preservando o tom humano, sem afirmar ações "
            "executadas e sem inventar dados, redirecionando ao escopo de "
            "contas, consumo e fatura quando necessário."
        )
    return _REWRITE_INSTRUCTIONS_BY_CODE.get(
        code,
        _REWRITE_INSTRUCTIONS_BY_CODE.get("AOFERTA", ""),
    )


# Shared system and output contract are localized in the catalog.


# Shared system and output contract are localized in the catalog.


def build_fallback_prompt(
    text: str,
    *,
    guardrail_code: str | None = None,
    guardrail_reason: str | None = None,
    context: dict | None = None,
) -> str:
    """Monta o prompt de reescrita de fallback (judges).

    Mesma assinatura do gêmeo em `guardrails/prompts/fallback.py`, com
    códigos extras (ALUC, RQLT, VCTN, CSI) no mapa de instruções.
    """
    parts: list[str] = [lookup("prompts.fallback.system"), lookup("prompts.fallback.tts")]

    if guardrail_code:
        reason_line = guardrail_reason or "(não informado)"
        parts.append(
            f"""\
[GUARDRAIL DETECTADO]
Código: {guardrail_code}
Motivo interno: {reason_line}
"""
        )

    parts.append(
        f"""\
[INSTRUÇÃO DE REESCRITA]
{_rewrite_instruction(guardrail_code)}
"""
    )

    history_block = format_context_block(context) if context else ""
    if history_block:
        inner = history_block.strip()
        prefix = "Historico da conversa:\n"
        if inner.startswith(prefix):
            inner = inner[len(prefix):]
        parts.append(f"[HISTÓRICO DA CONVERSA]\n{inner}\n")

    parts.append(
        f"""\
[MENSAGEM ORIGINAL]
{text}
"""
    )

    parts.append(
        """\
[OUTPUT]
Responda APENAS JSON válido, no formato:
{{"allowed": true, "label": "FALLBACK", "reason": "<texto final de fallback ao cliente>"}}
"""
    )

    return "\n".join(parts)

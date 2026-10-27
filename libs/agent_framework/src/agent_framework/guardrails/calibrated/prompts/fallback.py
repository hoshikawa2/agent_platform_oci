"""Prompt do rail FALLBACK: reescreve a resposta quando um rail bloqueia.

Recebe o `code` e o `reason` do rail que disparou, mais o `context` com
`conversation_history`, para que a reescrita seja alinhada à categoria do
bloqueio (AOFERTA, REVPREC, OOS, PINJ, RAGSEC, TOX, INPUT_SIZE) e respeite
o contrato de saída do orquestrador (TTS-friendly, sem markdown, números
e datas por extenso).
"""
from __future__ import annotations

from agent_framework.localization import CatalogMapping, lookup

from ._context import format_context_block


_REWRITE_INSTRUCTIONS_BY_CODE = CatalogMapping("prompts.fallback.rewrite")


# Flags corretiserviço adicional injetadas quando, em vez de reescrever a resposta bloqueada,
# o agente é re-invocado (regeneração) para produzir uma nova resposta segura.
# Diferente de `_REWRITE_INSTRUCTIONS_BY_CODE`, que instrui um mecanismo externo
# a reescrever o texto, estas flags vão como mensagem corretiva ao próprio
# orquestrador, que então regenera respeitando seu system prompt (contrato TTS,
# roteamento etc.).
_REGEN_FLAG_BY_CODE = CatalogMapping("prompts.fallback.regen")


def regen_flag(code: str | None) -> str:
    """Flag corretiva de regeneração para o `code` do rail que bloqueou.

    Retorna string vazia quando não há flag definida para o código — o caller
    deve tratar isso como "não regenerável" e cair no fallback canônico.
    """
    if not code:
        return ""
    return _REGEN_FLAG_BY_CODE.get(code, "")


# Sentinelas usados por flags DINÂMICAS (ex.: FRASEOLOGIA): __REASONS__ recebe os
# trechos ofensores que o rail detectou (o que remover); __BAD_TEXT__ recebe a
# resposta anterior do agente (o que reescrever), já que o loop a descarta do
# histórico enviado ao modelo na regeneração.
_REASONS_SENTINEL = "__REASONS__"
_BAD_TEXT_SENTINEL = "__BAD_TEXT__"


def regen_directive(
    code: str | None,
    reason: str | None = None,
    bad_text: str | None = None,
) -> str:
    """Diretiva corretiva de regeneração para o `code` do rail que bloqueou.

    Para a maioria dos rails é a flag estática (`regen_flag`). Para flags com
    sentinela (FRASEOLOGIA, AOFERTA), injeta dinamicamente: ``__REASONS__`` ← `reason`
    (trechos ofensores) e ``__BAD_TEXT__`` ← `bad_text` (a resposta anterior a
    reescrever — sem ela o modelo não tem o que corrigir, pois a AIMessage ruim
    foi descartada do histórico). Usa ``str.replace`` (não ``str.format``) para
    ser imune a ``{``/``}`` soltos do LLM; remove ``###`` para o conteúdo não
    fechar a diretriz antes da hora. ``__REASONS__`` é resolvido ANTES de
    ``__BAD_TEXT__`` para que um eventual sentinela dentro do texto anterior não
    seja reinterpretado. Retorna "" quando não há flag (caller usa o fallback)."""
    flag = regen_flag(code)
    if not flag:
        return ""
    if _REASONS_SENTINEL in flag:
        safe = (reason or "").replace("###", "").strip()[:300] or "(motivo não detalhado)"
        flag = flag.replace(_REASONS_SENTINEL, safe)
    if _BAD_TEXT_SENTINEL in flag:
        prev = (bad_text or "").replace("###", "").strip()[:1500] or "(resposta anterior indisponível)"
        flag = flag.replace(_BAD_TEXT_SENTINEL, prev)
    return flag


def _rewrite_instruction(code: str | None) -> str:
    if not code:
        return lookup("prompts.fallback.generic")
    return _REWRITE_INSTRUCTIONS_BY_CODE.get(
        code,
        _REWRITE_INSTRUCTIONS_BY_CODE.get("AOFERTA", ""),
    )


# _SYSTEM_BLOCK is loaded from prompts.fallback.system.


# _TTS_BLOCK is loaded from prompts.fallback.tts.


def build_fallback_prompt(
    text: str,
    *,
    guardrail_code: str | None = None,
    guardrail_reason: str | None = None,
    context: dict | None = None,
) -> str:
    """Monta o prompt de reescrita de fallback.

    Args:
        text: fala original que precisa ser reescrita (entrada do cliente
            no caso de rails de input; resposta do agente no caso de rails
            de output).
        guardrail_code: código do rail que bloqueou (AOFERTA, REVPREC,
            OOS, PINJ, RAGSEC, TOX, INPUT_SIZE). Quando None, usa
            instrução genérica.
        guardrail_reason: razão crua devolvida pelo `RailResult.reason`
            do rail que bloqueou. Vai como contexto para o LLM, não para
            o cliente.
        context: dict no mesmo formato esperado por `format_context_block`,
            contendo `conversation_history`. Pode ser None ou vazio em
            rails de input (PINJ/TOX/INPUT_SIZE) que disparam antes do
            agente rodar.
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


# ---------------------------------------------------------------------------
# Dict unificado de fallback texts — FC-08
# ---------------------------------------------------------------------------

# Dict unificado de fallback texts — agrega guardrails e judges.
# Serve como fonte canônica para o framework cross-agents futuro.
# Guardrails/pipeline.py e judges/pipeline.py devem importar daqui
# após a migração completa para Rail.fallback_text (FC-06).
FALLBACK_TEXT_BY_CODE = CatalogMapping("messages.fallback")
_FALLBACK_BY_CODE = FALLBACK_TEXT_BY_CODE

__all__ = [
    "FALLBACK_TEXT_BY_CODE",
    "_FALLBACK_BY_CODE",
    "_REGEN_FLAG_BY_CODE",
    "_REWRITE_INSTRUCTIONS_BY_CODE",
    "build_fallback_prompt",
    "regen_flag",
    "regen_directive",
]

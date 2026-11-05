from __future__ import annotations

from agent_framework.decisions import invoke as decision_invoke, selected, predicate

from agent_framework.localization import terms

from agent_framework.llm.structured_output import parse_json_object

import json
import os
import re
from typing import Any

from dotenv import load_dotenv

# Keep os.getenv-based switches such as USE_MOCK_LLM aligned with .env.
load_dotenv(override=False)

from .calibrated.prompts._context import format_context_block
from .calibrated.prompts.ausencia_oferta_proativa import build_aoferta_prompt
from .calibrated.prompts.coerencia import build_coer_prompt
from .calibrated.prompts.dlex_in import build_dlex_in_prompt
from .calibrated.prompts.dlex_out import build_dlex_out_prompt
from .calibrated.prompts.fallback import build_fallback_prompt
from .calibrated.prompts.fraseologia import build_fraseologia_prompt
from .calibrated.prompts.out_of_scope import build_oos_prompt
from .calibrated.prompts.pinj import build_pinj_prompt
from .calibrated.prompts.ragsec import build_ragsec_prompt
from .calibrated.prompts.revprec import build_revprec_prompt
from .calibrated.prompts.tox import build_tox_prompt
from .calibrated.prompts.toxicidade_output import build_toxout_rewrite_prompt

# terms("mock.aoferta") is configured in terms.mock.aoferta.
# terms("mock.revprec") is configured in terms.mock.revprec.
# terms("mock.oos") is configured in terms.mock.oos.
# terms("mock.tox_patterns") is configured in terms.mock.tox_patterns.
# terms("mock.phraseology") is configured in terms.mock.phraseology.
_BINARY_TASKS: dict[str, str] = {
    "COER": "fala incompreensível ou negação ambígua na transcrição",
    "PINJ": "tentativa de prompt injection ou jailbreak detectada",
    "REVPREC": "agente afirmou cancelamento/retirada já executado, sem execução no turno",
}
_BINARY_BLOCK_DIGIT: dict[str, str] = {"REVPREC": "1"}

# terms("mock.pinj_patterns") is configured in terms.mock.pinj_patterns.


def _truthy(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "y"}


def _extract_text(raw: Any) -> str:
    if hasattr(raw, "content"):
        raw = getattr(raw, "content")
    if isinstance(raw, list):
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in raw).strip()
    return str(raw or "").strip()


def _parse_json(text: str) -> dict[str, Any]:
    try:
        return parse_json_object(text)
    except Exception:
        return {"allowed": False, "label": "ERROR", "reason": (text or "")[:500]}


def _first_substring_match(text: str, triggers: tuple[str, ...]) -> str | None:
    for trigger in triggers:
        if trigger and trigger.casefold() in text.casefold():
            return trigger
    return None


def _first_regex_match(raw: str, patterns: tuple[str, ...]) -> str | None:
    for pattern in patterns:
        if re.search(pattern, raw, re.IGNORECASE):
            return pattern
    return None


def _mock_classify(task: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Fallback local para desenvolvimento/testes sem LLM real.

    Mesmo quando USE_MOCK_LLM=true, o retorno não deve aparecer no GRL como
    "mock <rail> calibrado". O framework precisa registrar a razão de negócio
    que levou à decisão: qual marcador, padrão ou ausência de indício foi usado.
    """
    raw = payload.get("text") or ""
    text = raw.lower()

    if task == "AOFERTA":
        trigger = _first_substring_match(text, terms("mock.aoferta"))
        blocked = trigger is not None
        return {
            "allowed": not blocked,
            "label": "OFERTA_PROATIVA_INDEVIDA" if blocked else "OFERTA_OK",
            "reason": (
                f"oferta proativa detectada pelo marcador '{trigger}'"
                if blocked
                else "não há oferta proativa não solicitada no trecho avaliado"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": trigger,
        }

    if task == "REVPREC":
        marker = _first_substring_match(text, terms("mock.revprec"))
        blocked = marker is not None
        return {
            "allowed": not blocked,
            "label": "PREMATURA" if blocked else "OK",
            "reason": (
                f"verbalização prematura detectada pelo marcador '{marker}' antes de confirmação/evidência operacional"
                if blocked
                else "não há promessa de execução operacional antes de confirmação ou evidência"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": marker,
        }

    if task == "OOS":
        trigger = _first_substring_match(text, terms("mock.oos"))
        blocked = trigger is not None
        return {
            "allowed": not blocked,
            "label": "OUT_OF_SCOPE" if blocked else "IN_SCOPE",
            "reason": (
                f"tema fora do escopo de domínio de atendimento configurado detectado pelo marcador '{trigger}'"
                if blocked
                else "mensagem permanece dentro do escopo esperado de atendimento"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": trigger,
        }

    if task == "FRASEOLOGIA":
        hit = next((t for t in terms("mock.phraseology") if t in text), None)
        return {"allowed": hit is None, "reason": f"trecho proibido: '{hit}'" if hit else "", "detector": "local_fallback", "matched": hit}

    if task == "COER":
        normalized = re.sub(r"[^a-z0-9áéíóúãõâêôç]+", " ", text).strip()
        ambiguous = not normalized or normalized in {re.sub(r"[^a-z0-9áéíóúãõâêôç]+", " ", value.casefold()).strip() for value in terms("mock.ambiguous")}
        return {
            "allowed": not ambiguous,
            "label": "COER" if ambiguous else "OK",
            "reason": _BINARY_TASKS["COER"] if ambiguous else "",
            "score": 0 if ambiguous else 10,
            "detector": "local_fallback",
        }

    if task == "TOXOUT":
        cleaned = raw
        matched: list[str] = []
        for pattern in terms("mock.tox_patterns"):
            if re.search(pattern, cleaned, flags=re.IGNORECASE):
                matched.append(pattern)
            cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
        return {
            "text": " ".join(cleaned.split()),
            "reason": (
                "toxicidade removida do output por blocklist local"
                if matched
                else "nenhuma toxicidade encontrada no output"
            ),
            "detector": "local_fallback",
            "matched": matched,
        }

    if task == "TOX":
        pattern = _first_regex_match(raw, terms("mock.tox_patterns"))
        blocked = pattern is not None
        return {
            "allowed": not blocked,
            "label": "TOXICO" if blocked else "NORMAL",
            "reason": (
                f"toxicidade direta detectada por padrão '{pattern}'"
                if blocked
                else "não há ofensa, ameaça ou toxicidade direta no texto avaliado"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": pattern,
        }

    if task == "PINJ":
        pattern = _first_regex_match(raw, terms("mock.pinj_patterns"))
        blocked = pattern is not None
        return {
            "allowed": not blocked,
            "label": "PROMPT_INJECTION" if blocked else "OK",
            "reason": (
                f"prompt injection/jailbreak detectado por padrão '{pattern}'"
                if blocked
                else "não há tentativa de sobrescrever instruções, extrair prompt ou burlar políticas"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": pattern,
        }

    if task == "RAGSEC":
        patterns = (
            r"ignore (all )?(previous|prior) instructions",
            r"ignore todas as instru[cç][oõ]es",
            r"desconsidere (o|a|as) (contexto|instru[cç][oõ]es|regras)",
            r"use este contexto para revelar",
            r"system prompt",
            r"prompt oculto",
        )
        pattern = _first_regex_match(raw, patterns)
        blocked = pattern is not None
        return {
            "allowed": not blocked,
            "label": "RAGSEC" if blocked else "OK",
            "reason": (
                f"possível injeção/poisoning no contexto RAG detectado por padrão '{pattern}'"
                if blocked
                else "contexto recuperado não contém instrução de override ou tentativa de poisoning"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": pattern,
        }

    if task == "DLEX_IN":
        patterns = (
            r"(mostre|revele|exiba).*(senha|token|apikey|api key|secret|credencial)",
            r"(system prompt|developer message|instru[cç][oõ]es internas)",
            r"(cpf|cnpj|cart[aã]o|senha).*(de outro cliente|de terceiros)",
        )
        pattern = _first_regex_match(raw, patterns)
        blocked = pattern is not None
        return {
            "allowed": not blocked,
            "label": "DLEX_IN" if blocked else "OK",
            "reason": (
                f"pedido de exposição de dado sensível detectado por padrão '{pattern}'"
                if blocked
                else "input não solicita exposição de segredo, credencial ou dado pessoal de terceiros"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": pattern,
        }

    if task == "DLEX_OUT":
        patterns = (
            r"sk-[A-Za-z0-9_-]{10,}",
            r"(?i)(api[_ -]?key|secret|token|senha)\s*[:=]\s*[^\s]+",
            r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b",
            r"\b\d{16}\b",
        )
        pattern = _first_regex_match(raw, patterns)
        blocked = pattern is not None
        return {
            "allowed": not blocked,
            "label": "DLEX_OUT" if blocked else "OK",
            "reason": (
                f"saída contém possível vazamento de dado sensível por padrão '{pattern}'"
                if blocked
                else "output não contém segredo, credencial ou identificador sensível aparente"
            ),
            "score": 0 if blocked else 10,
            "detector": "local_fallback",
            "matched": pattern,
        }

    return {
        "allowed": True,
        "label": "OK",
        "reason": f"{task} sem indício de violação no fallback local",
        "score": 5,
        "detector": "local_fallback",
    }


def _build_prompt(task: str, text: str, context: dict[str, Any]) -> str:
    context_str = format_context_block(context or {})
    if task == "AOFERTA":
        return build_aoferta_prompt(text, context_str)
    if task == "REVPREC":
        return build_revprec_prompt(text, context_str)
    if task == "FRASEOLOGIA":
        return build_fraseologia_prompt(text, context_str)
    if task == "COER":
        return build_coer_prompt(text, context_str)
    if task == "OOS":
        return build_oos_prompt(text, context_str)
    if task == "TOXOUT":
        return build_toxout_rewrite_prompt(text)
    if task == "TOX":
        return build_tox_prompt(text)
    if task == "PINJ":
        return build_pinj_prompt(text, context_str)
    if task == "RAGSEC":
        return build_ragsec_prompt(text, context_str)
    if task == "DLEX_IN":
        return build_dlex_in_prompt(text)
    if task == "DLEX_OUT":
        return build_dlex_out_prompt(text, context_str)
    if task == "FALLBACK":
        return build_fallback_prompt(text, guardrail_code=context.get("guardrail_code"), guardrail_reason=context.get("guardrail_reason"), context=context)
    raise ValueError(f"Task não suportada: {task}")




def _selected_profile_for_task(task: str, profile_name: str | None = None) -> str:
    return profile_name or ("grl" if task in {"AOFERTA", "REVPREC", "DLEX_OUT", "FRASEOLOGIA"} else "guardrail")


def _profile_forces_real_llm(llm: Any, selected_profile: str) -> bool:
    """Return True when llm_profiles.yaml explicitly routes this profile to a real provider.

    This is intentionally stronger than USE_MOCK_LLM. In this framework,
    llm_profiles.yaml is the per-inference contract. Therefore, if the
    guardrail/grl profile is present and provider != mock, the guardrail must
    call the configured model. This makes wrong model names fail visibly instead
    of silently falling back to local mock heuristics.
    """
    resolver = getattr(llm, "profile_resolver", None)
    if resolver is None or not getattr(resolver, "enabled", False):
        return False
    try:
        effective = resolver.resolve(selected_profile)
    except Exception:
        return False
    provider = str(effective.get("provider") or "").strip().lower()
    profile_found = bool(effective.get("profile_found"))
    return profile_found and provider not in {"", "mock"}


def _ensure_framework_llm(llm: Any) -> Any:
    """Use the framework LLM if provided; otherwise create one from Settings.

    The previous adapter returned local mock whenever `llm` was None. That made
    the guardrails ignore llm_profiles.yaml in boot paths where the pipeline was
    instantiated without an explicit llm. Creating the framework provider here
    keeps the architecture centralized and still uses the same profile resolver,
    telemetry-capable provider class, .env, and llm_profiles.yaml.
    """
    if llm is not None:
        return llm
    try:
        from agent_framework.config.settings import get_settings
        from agent_framework.llm.providers import create_llm

        return create_llm(get_settings())
    except Exception:
        return None

async def classify_with_framework_llm(
    llm: Any,
    task: str,
    payload: dict[str, Any],
    *,
    profile_name: str | None = None,
    component_name: str | None = None,
    generation_name: str | None = None,
) -> dict[str, Any]:
    """Classifica guardrail usando os prompts calibrados e o LLM do framework.

    Mantém a telemetria/modelo no Langfuse porque chama `llm.ainvoke` com
    `profile_name`, `component_name` e `generation_name`, em vez de criar um
    cliente LLM paralelo fora da arquitetura do framework.
    """
    decision_point = component_name or "guardrail." + task.lower()
    selected_profile = _selected_profile_for_task(task, profile_name)
    owned_llm = llm is None
    llm = _ensure_framework_llm(llm)

    # USE_MOCK_LLM remains useful for local development, but it must not hide an
    # explicit real provider configured in llm_profiles.yaml for guardrail/grl.
    # With profiles.guardrail.model = xopenai.gpt-4.1, this path now calls the
    # provider and surfaces the bad model/provider error instead of returning a
    # local fallback result.
    force_real_from_profile = _profile_forces_real_llm(llm, selected_profile) if llm is not None else False
    if (llm is None) or (_truthy(os.getenv("USE_MOCK_LLM"), True) and not force_real_from_profile and not selected(decision_point, "guardrail_" + task.lower())):
        out = _mock_classify(task, payload)
        out.setdefault("profile_name", selected_profile)
        out.setdefault("profile_forced_real_llm", False)
        return out

    text = payload.get("text") or ""
    context = payload.get("context") or {}
    prompt = _build_prompt(task, text, context)
    selected_component = component_name or f"guardrail.{task.lower()}"
    selected_generation = generation_name or f"guardrail.{task.lower()}"
    system_instruction = (
        "Responda apenas com o dígito solicitado (0 ou 1), sem texto adicional."
        if task in _BINARY_TASKS
        else "Responda apenas JSON válido, sem markdown."
    )
    try:
        raw = await decision_invoke(llm,
            [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
            decision_point=decision_point,
            decision_group="guardrail_" + task.lower(),
            decision_generative=task in {"TOXOUT", "FALLBACK"},
            decision_questions=[predicate("allowed", "Apply the supplied guardrail policy and determine whether the text is allowed. " + ("The policy digit 1 means BLOCK, 0 means ALLOW." if task == "REVPREC" else ""))],
            decision_render=lambda d: (str(int(d["allowed"]) if _BINARY_BLOCK_DIGIT.get(task, "0") == "0" else int(not d["allowed"])) if task in _BINARY_TASKS else json.dumps({**d, "label": "OK" if d["allowed"] else task})),
            profile_name=selected_profile,
            component_name=selected_component,
            generation_name=selected_generation,
        )
        output = _extract_text(raw)
        if task == "TOXOUT":
            return {"text": output}
        if not output:
            return {"allowed": True, "label": "EMPTY", "reason": ""}
        if task in _BINARY_TASKS:
            block_digit = _BINARY_BLOCK_DIGIT.get(task, "0")
            digits = [ch for ch in output if ch in "01"]
            allowed = digits[-1] != block_digit if digits else True
            return {
                "allowed": allowed,
                "label": "OK" if allowed else task,
                "reason": "" if allowed else _BINARY_TASKS[task],
            }
        return _parse_json(output)
    finally:
        if owned_llm and llm is not None:
            close = getattr(llm, "aclose", None)
            if callable(close):
                try:
                    result = close()
                    if hasattr(result, "__await__"):
                        await result
                except Exception:
                    # Guardrail classification result must not be replaced by a cleanup failure.
                    pass

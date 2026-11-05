"""Isolated TypeSafe API adapter. Uses the verified `noul` wire primitive.

Choice is implemented as independent binary evaluations with strict rejection of
ambiguous outcomes. This is an adapter strategy, NOT a native TypeSafe choice
contract. The framework's original decision engine is never changed.
"""
from __future__ import annotations
import os
import logging
import json

logger = logging.getLogger("agent_framework.decisions")

class TypeSafeContractError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _wire_name(index: int, option: int | None = None) -> str:
    return f"__jev_q{index}" if option is None else f"__jev_q{index}_o{option}"


def build_request(state: str, questions: list[dict]) -> dict:
    converted = {}
    for i, question in enumerate(questions):
        kind = question["type"]
        if kind == "predicate":
            converted[_wire_name(i)] = {"type": "noul", "instructions": question["instructions"]}
        elif kind == "choice":
            options = question["choices"]
            if not options:
                raise TypeSafeContractError("EMPTY_CHOICE")
            for j, option in enumerate(options):
                # Do not interpolate the user's state into the instruction.
                converted[_wire_name(i, j)] = {
                    "type": "noul",
                    "instructions": (
                        f"Assess whether '{option['value']}' is the correct selection for "
                        f"the decision described here: {question['instructions']}. "
                        "Evaluate the supplied state and policy; answer yes only if this "
                        "specific option is appropriate."
                    ),
                }
        elif kind == "score":
            # The direct API score contract has not been verified. Fail closed.
            raise TypeSafeContractError("UNSUPPORTED_DIRECT_SCORE")
        else:
            raise TypeSafeContractError("UNSUPPORTED_QUESTION_TYPE")
    return {"model": os.getenv("JEV_MODEL", "jev-latest"), "state": state, "questions": converted}


def _probability(answer: object) -> float:
    if not isinstance(answer, dict) or answer.get("type") not in (None, "noul", "predicate"):
        raise TypeSafeContractError("INVALID_NOUL_ANSWER")
    value = answer.get("noul", answer.get("probability"))
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise TypeSafeContractError("INVALID_NOUL_PROBABILITY")
    return float(value)


def normalize_answers(response: dict, questions: list[dict]) -> list[dict]:
    if not isinstance(response, dict) or not isinstance(response.get("answers"), dict):
        raise TypeSafeContractError("INVALID_ANSWERS_CONTAINER")
    answers = response["answers"]
    expected = set()
    for i, q in enumerate(questions):
        if q["type"] == "choice":
            expected.update(_wire_name(i, j) for j in range(len(q["choices"])))
        else:
            expected.add(_wire_name(i))
    if set(answers) != expected:
        raise TypeSafeContractError("MISSING_OR_EXTRA_ANSWER")
    result = []
    for i, q in enumerate(questions):
        kind = q["type"]
        if kind == "predicate":
            result.append({"name": q["name"], "type": "predicate", "probability": _probability(answers[_wire_name(i)])})
        elif kind == "choice":
            probabilities = [_probability(answers[_wire_name(i, j)]) for j in range(len(q["choices"]))]
            ranked = sorted(range(len(probabilities)), key=lambda j: probabilities[j], reverse=True)
            winner, runner_up = probabilities[ranked[0]], probabilities[ranked[1]] if len(ranked) > 1 else 0.0
            # Require a single positive, unambiguous choice. Low confidence
            # remains subject to the unchanged JEV_MIN_CONFIDENCE in client.py.
            if os.getenv("JEV_DECISION_DIAGNOSTICS", "false").strip().lower() == "true":
                logger.info("jev.choice.diagnostics question_index=%d probabilities=%s winner_index=%d winner=%.4f runner_up=%.4f margin=%.4f status=%s",
                            i, json.dumps([round(v, 4) for v in probabilities]), ranked[0],
                            winner, runner_up, winner - runner_up,
                            "ambiguous" if winner <= 0.5 or winner - runner_up < 0.15 else "candidate")
            if winner <= 0.5 or winner - runner_up < 0.15:
                raise TypeSafeContractError("AMBIGUOUS_DIRECT_CHOICE")
            result.append({"name": q["name"], "type": "choice",
                           "choice": q["choices"][ranked[0]]["value"], "confidence": winner,
                           "option_probabilities": probabilities})
        else:
            raise TypeSafeContractError("UNSUPPORTED_DIRECT_QUESTION_TYPE")
    return result

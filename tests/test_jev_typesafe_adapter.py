import json
from unittest.mock import AsyncMock
from urllib.error import HTTPError
import pytest
from agent_framework.decisions import client
from agent_framework.decisions.adapters.typesafe import build_request, normalize_answers, TypeSafeContractError

@pytest.mark.asyncio
async def test_default_provider_unchanged(monkeypatch):
    monkeypatch.delenv("DECISION_PROVIDER", raising=False)
    llm = type("LLM", (), {"ainvoke": AsyncMock(return_value="legacy")})()
    monkeypatch.setattr(client, "_post", lambda body: pytest.fail("JEV transport called"))
    assert await client.invoke(llm, [{"content": "x"}], decision_point="route_continuity",
                               decision_questions=[], profile_name="route_continuity") == "legacy"
    llm.ainvoke.assert_awaited_once_with([{"content": "x"}], profile_name="route_continuity")

@pytest.mark.asyncio
async def test_typesafe_noul(monkeypatch):
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setenv("JEV_MODEL", "jev-latest")
    captured = []
    def transport(body):
        captured.append(body)
        return {"model": "jev-1.14.0", "answers": {"__jev_q0": {"type": "noul", "noul": .98}}}
    monkeypatch.setattr(client, "_post", transport)
    result = await client.evaluate("guardrail.pinj", [], [client.predicate("allowed")])
    assert result["allowed"] is True and result["confidence"] == pytest.approx(.98)
    assert captured[0]["questions"]["__jev_q0"]["type"] == "noul"
    assert "state" in captured[0] and "input" not in captured[0]

@pytest.mark.asyncio
async def test_vercel_contract_not_modified(monkeypatch):
    monkeypatch.setenv("JEV_ENDPOINT", "https://ai-gateway.vercel.sh/v1/decisions")
    captured = []
    def transport(body):
        captured.append(body)
        return {"answers": [{"name": "allowed", "type": "predicate", "probability": .95}]}
    monkeypatch.setattr(client, "_post", transport)
    result = await client.evaluate("guardrail.pinj", [], [client.predicate("allowed")])
    assert result["allowed"] is True
    assert "input" in captured[0] and "state" not in captured[0]
    assert isinstance(captured[0]["questions"], list)

@pytest.mark.asyncio
async def test_invalid_direct_response_falls_back_once(monkeypatch):
    monkeypatch.setenv("DECISION_PROVIDER", "jev")
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setattr(client, "_post", lambda body: {"answers": {}})
    llm = type("LLM", (), {"ainvoke": AsyncMock(return_value="original")})()
    assert await client.invoke(llm, [], decision_point="guardrail.revprec",
                               decision_questions=[client.predicate("allowed")]) == "original"
    llm.ainvoke.assert_awaited_once()

@pytest.mark.asyncio
async def test_http_error_diagnostic_without_body(monkeypatch, caplog):
    monkeypatch.setenv("DECISION_PROVIDER", "jev")
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    def reject(body):
        raise HTTPError("https://api.typesafe.ai/v1/systemone", 400, "SECRET_BODY", {}, None)
    monkeypatch.setattr(client, "_post", reject)
    llm = type("LLM", (), {"ainvoke": AsyncMock(return_value="original")})()
    assert await client.invoke(llm, [], decision_point="route_continuity",
                               decision_questions=[client.choice("decision", ["CONTINUE", "ROUTE"])]) == "original"
    assert "http_status=400" in caplog.text
    assert "SECRET_BODY" not in caplog.text

@pytest.mark.asyncio
async def test_fallback_disabled_raises(monkeypatch):
    monkeypatch.setenv("DECISION_PROVIDER", "jev")
    monkeypatch.setenv("DECISION_FALLBACK_TO_CURRENT", "false")
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setattr(client, "_post", lambda body: {"answers": {}})
    llm = type("LLM", (), {"ainvoke": AsyncMock()})()
    with pytest.raises(TypeSafeContractError):
        await client.invoke(llm, [], decision_point="guardrail.pinj", decision_questions=[client.predicate("allowed")])
    llm.ainvoke.assert_not_awaited()

@pytest.mark.asyncio
async def test_http_422_schema_diagnostic_redacts_user_data(monkeypatch, caplog):
    import io
    monkeypatch.setenv("DECISION_PROVIDER", "jev")
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    def reject(body):
        error = {"detail": [{"type": "missing", "loc": ["body", "questions", "private-user-input", "choices"],
                             "msg": "SECRET_PASSWORD", "input": "SECRET_PASSWORD"}]}
        raise HTTPError("https://api.typesafe.ai/v1/systemone", 422, "invalid", {},
                        io.BytesIO(json.dumps(error).encode()))
    monkeypatch.setattr(client, "_post", reject)
    llm = type("LLM", (), {"ainvoke": AsyncMock(return_value="original")})()
    assert await client.invoke(llm, [], decision_point="route_continuity",
                               decision_questions=[client.choice("decision", ["CONTINUE", "ROUTE"])]) == "original"
    assert "http_status=422" in caplog.text
    assert "http_schema=missing:body.questions.choices" in caplog.text
    assert "SECRET_PASSWORD" not in caplog.text
    assert "private-user-input" not in caplog.text

@pytest.mark.asyncio
async def test_low_confidence_has_specific_error_code(monkeypatch, caplog):
    monkeypatch.setenv("DECISION_PROVIDER", "jev")
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setenv("JEV_MIN_CONFIDENCE", "0.9")
    monkeypatch.setattr(client, "_post", lambda body: {"answers": {"__jev_q0": {"type": "noul", "noul": 0.6}}})
    llm = type("LLM", (), {"ainvoke": AsyncMock(return_value="original")})()
    assert await client.invoke(llm, [], decision_point="guardrail.revprec",
                               decision_questions=[client.predicate("allowed")]) == "original"
    assert "error_code=CONFIDENCE_BELOW_THRESHOLD" in caplog.text

@pytest.mark.asyncio
async def test_revprec_noul_probability_not_misread_as_confidence(monkeypatch, caplog):
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setenv("JEV_MIN_CONFIDENCE", "0.7")
    monkeypatch.setattr(client, "_post", lambda body: {"answers": {"__jev_q0": {"type": "noul", "noul": .61}}})
    with pytest.raises(ValueError, match="CONFIDENCE_BELOW_THRESHOLD"):
        await client.evaluate("guardrail.revprec", [], [client.predicate("allowed")])
    assert "('allowed', 0.61)" in caplog.text
    assert "confidence=0.6100" in caplog.text

@pytest.mark.asyncio
async def test_revprec_negative_predicate_confidence(monkeypatch):
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setenv("JEV_MIN_CONFIDENCE", "0.7")
    monkeypatch.setattr(client, "_post", lambda body: {"answers": {"__jev_q0": {"type": "noul", "noul": .12}}})
    result = await client.evaluate("guardrail.revprec", [], [client.predicate("allowed")])
    assert result["allowed"] is False
    assert result["confidence"] == pytest.approx(.88)

@pytest.mark.asyncio
async def test_opt_in_choice_diagnostics_rejected_and_fallback(monkeypatch, caplog):
    import logging
    monkeypatch.setenv("DECISION_PROVIDER", "jev")
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setenv("JEV_DECISION_DIAGNOSTICS", "true")
    monkeypatch.setenv("JEV_MIN_CONFIDENCE", "0.60")
    monkeypatch.setattr(client, "_post", lambda body: {"model": "jev-1.14.0", "answers": {
        "__jev_q0_o0": {"type": "noul", "noul": .56},
        "__jev_q0_o1": {"type": "noul", "noul": .35}}})
    llm = type("LLM", (), {"ainvoke": AsyncMock(return_value="current-result")})()
    with caplog.at_level(logging.INFO, logger="agent_framework.decisions"):
        output = await client.invoke(llm, [{"content": "PRIVATE_CUSTOMER_TEXT"}],
                                     decision_point="transaction_intent_shift",
                                     decision_questions=[client.choice("decision", ["CONTINUE", "SHIFT"])])
    assert output == "current-result"
    assert "jev.choice.diagnostics" in caplog.text
    assert '"option_probabilities":[0.56,0.35]' in caplog.text
    assert "status=rejected_low_confidence" in caplog.text
    assert "PRIVATE_CUSTOMER_TEXT" not in caplog.text

@pytest.mark.asyncio
async def test_opt_in_choice_diagnostics_accepted(monkeypatch, caplog):
    import logging
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setenv("JEV_DECISION_DIAGNOSTICS", "true")
    monkeypatch.setenv("JEV_MIN_CONFIDENCE", "0.60")
    monkeypatch.setattr(client, "_post", lambda body: {"model": "jev-1.14.0", "answers": {
        "__jev_q0_o0": {"type": "noul", "noul": .2},
        "__jev_q0_o1": {"type": "noul", "noul": .88}}})
    with caplog.at_level(logging.INFO, logger="agent_framework.decisions"):
        result = await client.evaluate("transaction_intent_shift", [],
                                       [client.choice("decision", ["CONTINUE", "SHIFT"])])
    assert result["decision"] == "SHIFT"
    assert result["confidence"] == pytest.approx(.88)
    assert '"selected_option_index":1' in caplog.text
    assert "status=accepted" in caplog.text

@pytest.mark.asyncio
async def test_diagnostics_off_by_default(monkeypatch, caplog):
    import logging
    monkeypatch.delenv("JEV_DECISION_DIAGNOSTICS", raising=False)
    monkeypatch.setenv("JEV_ENDPOINT", "https://api.typesafe.ai/v1/systemone")
    monkeypatch.setenv("JEV_MIN_CONFIDENCE", "0.6")
    monkeypatch.setattr(client, "_post", lambda body: {"answers": {
        "__jev_q0_o0": {"noul": .9}, "__jev_q0_o1": {"noul": .1}}})
    with caplog.at_level(logging.INFO, logger="agent_framework.decisions"):
        await client.evaluate("transaction_intent_shift", [], [client.choice("decision", ["A", "B"])])
    assert "jev.choice.diagnostics" not in caplog.text
    assert "jev.decision.diagnostics" not in caplog.text

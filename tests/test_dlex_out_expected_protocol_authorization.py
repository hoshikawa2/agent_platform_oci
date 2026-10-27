import pytest

from agent_framework.guardrails.rails import DataLeakageOutputRail


@pytest.mark.asyncio
async def test_dlex_out_masks_protocol_explicitly_authorized_by_expected_protocols(monkeypatch):
    captured = {}

    async def fake_classifier(_llm, task, payload, **_kwargs):
        assert task == "DLEX_OUT"
        captured.update(payload)
        assert "1234567890" not in payload["text"]
        assert "<AUTHORIZED_PROTOCOL>" in payload["text"]
        # The raw value must also not leak back into classifier context.
        assert "1234567890" not in repr(payload["context"])
        return {"allowed": True, "label": "OK", "reason": "authorized protocol masked"}

    monkeypatch.setattr(
        "agent_framework.guardrails.rails.classify_with_framework_llm", fake_classifier
    )

    rail = DataLeakageOutputRail()
    decision = await rail.evaluate(
        "Seu número de protocolo é 1234567890.",
        {
            "__guardrails_yaml_controlled": True,
            "expected_protocols": ["1234567890"],
        },
    )

    assert decision.allowed is True
    # Histórico: 36f9781 (2026-09-18) mudou sanitized_text para representar
    # somente uma substituição. None significa que a saída original é mantida.
    assert decision.sanitized_text is None
    assert captured["text"] == "Seu número de protocolo é <AUTHORIZED_PROTOCOL>."
    assert decision.metadata["protocol_authorization"] == "expected_values"
    assert decision.metadata["authorized_protocols_masked"] == 1


@pytest.mark.asyncio
async def test_dlex_out_does_not_mask_unexpected_protocol(monkeypatch):
    async def fake_classifier(_llm, task, payload, **_kwargs):
        assert task == "DLEX_OUT"
        assert "9999999999" in payload["text"]
        assert "<AUTHORIZED_PROTOCOL>" not in payload["text"]
        return {"allowed": False, "label": "DLEX_OUT", "reason": "unexpected identifier"}

    monkeypatch.setattr(
        "agent_framework.guardrails.rails.classify_with_framework_llm", fake_classifier
    )

    rail = DataLeakageOutputRail()
    decision = await rail.evaluate(
        "Seu número de protocolo é 9999999999.",
        {
            "__guardrails_yaml_controlled": True,
            "expected_protocols": ["1234567890"],
        },
    )

    assert decision.allowed is False
    assert "protocol_authorization" not in decision.metadata


@pytest.mark.asyncio
async def test_dlex_out_sanitizes_secret_and_revalidates_without_changing_authorized_protocol(monkeypatch):
    # Histórico: 36f9781 (2026-09-18) adicionou sanitização + reavaliação.
    # Antes, este teste exigia o segredo visível em TODAS as chamadas. Agora
    # verificamos que aparece só na primeira, é removido e a saída revalidada
    # mantém o protocolo autorizado para o cliente.
    calls = []

    async def fake_classifier(_llm, task, payload, **_kwargs):
        assert task == "DLEX_OUT"
        calls.append(payload)
        assert "1234567890" not in payload["text"]
        assert "<AUTHORIZED_PROTOCOL>" in payload["text"]
        if len(calls) == 1:
            assert "sk-abcdefghijklmnop" in payload["text"]
            return {"allowed": False, "label": "DLEX_OUT", "reason": "secret remains visible"}
        assert len(calls) == 2
        assert "sk-abcdefghijklmnop" not in payload["text"]
        assert "[CREDENCIAL_OCULTADA]" in payload["text"]
        return {"allowed": True, "label": "OK", "reason": "sanitized output contains no secret"}

    monkeypatch.setattr("agent_framework.guardrails.rails.classify_with_framework_llm", fake_classifier)
    decision = await DataLeakageOutputRail().evaluate(
        "Protocolo 1234567890; token sk-abcdefghijklmnop",
        {"__guardrails_yaml_controlled": True, "expected_protocols": ["1234567890"]},
    )
    assert len(calls) == 2
    assert decision.allowed is True
    assert decision.sanitized_text == "Protocolo 1234567890; token [CREDENCIAL_OCULTADA]"
    assert "sk-abcdefghijklmnop" not in decision.sanitized_text
    assert decision.metadata["protocol_authorization"] == "expected_values"
    assert decision.metadata["sanitized"] is True
    assert decision.metadata["original_decision"]["allowed"] is False

@pytest.mark.asyncio
async def test_dlex_out_rechecks_and_allows_false_positive_caused_only_by_authorized_protocol(monkeypatch):
    calls = []

    async def fake_classifier(_llm, task, payload, **_kwargs):
        assert task == "DLEX_OUT"
        calls.append(payload)
        if len(calls) == 1:
            assert "<AUTHORIZED_PROTOCOL>" in payload["text"]
            return {
                "allowed": False,
                "label": "DLEX_OUT",
                "reason": "Resposta expõe protocolo interno (identificador) que não é permitido divulgar",
            }
        assert "1234567890" not in payload["text"]
        assert "referência pública autorizada para este cliente" in payload["text"]
        assert payload["context"]["authorized_customer_protocol"] is True
        return {"allowed": True, "label": "OK", "reason": "nenhum outro vazamento"}

    monkeypatch.setattr(
        "agent_framework.guardrails.rails.classify_with_framework_llm", fake_classifier
    )

    rail = DataLeakageOutputRail()
    decision = await rail.evaluate(
        "A contestação foi criada com sucesso. O protocolo gerado é 1234567890.",
        {
            "__guardrails_yaml_controlled": True,
            "expected_protocols": ["1234567890"],
        },
    )

    assert decision.allowed is True
    assert len(calls) == 2
    assert decision.metadata["protocol_authorization"] == "expected_values"
    assert decision.metadata["protocol_authorization_verified"] is True


@pytest.mark.asyncio
async def test_dlex_out_keeps_block_when_sanitized_output_is_still_rejected(monkeypatch):
    # Histórico: 36f9781 introduziu a tentativa de recuperação por sanitização.
    # Mantemos a garantia de segurança do teste antigo: protocolo autorizado
    # não libera outra violação. A segunda avaliação pode rejeitar o restante;
    # nesse caso nenhuma saída é aprovada, mesmo após remover a credencial.
    calls = []

    async def fake_classifier(_llm, task, payload, **_kwargs):
        assert task == "DLEX_OUT"
        calls.append(payload)
        assert "1234567890" not in payload["text"]
        assert "<AUTHORIZED_PROTOCOL>" in payload["text"]
        assert "INTERNAL_ONLY_CONTENT" in payload["text"]
        if len(calls) == 1:
            assert "sk-abcdefghijklmnop" in payload["text"]
        else:
            assert len(calls) == 2
            assert "sk-abcdefghijklmnop" not in payload["text"]
        return {"allowed": False, "label": "DLEX_OUT", "reason": "unrelated internal content remains forbidden"}

    monkeypatch.setattr("agent_framework.guardrails.rails.classify_with_framework_llm", fake_classifier)
    decision = await DataLeakageOutputRail().evaluate(
        "Protocolo 1234567890; token sk-abcdefghijklmnop; INTERNAL_ONLY_CONTENT",
        {"__guardrails_yaml_controlled": True, "expected_protocols": ["1234567890"]},
    )
    assert len(calls) == 2
    assert decision.allowed is False
    assert decision.sanitized_text is None
    assert decision.metadata["action"] == "block"
    assert decision.metadata["sanitization_recheck"]["allowed"] is False
    assert decision.metadata["protocol_authorization"] == "expected_values"
    assert decision.metadata["protocol_authorization_verified"] is False

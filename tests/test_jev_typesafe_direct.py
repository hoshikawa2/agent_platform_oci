import json
from unittest.mock import patch
import pytest
from agent_framework.decisions import client

@pytest.mark.asyncio
async def test_direct_predicate_contract(monkeypatch):
    monkeypatch.setenv('JEV_ENDPOINT','https://api.typesafe.ai/v1/systemone')
    monkeypatch.setenv('JEV_MODEL','jev-latest')
    monkeypatch.setenv('JEV_MIN_CONFIDENCE','0.7')
    captured=[]
    def fake_post(body):
        captured.append(body)
        return {'model':'jev-latest','answers':{'billing':{'type':'noul','noul':0.98}}}
    monkeypatch.setattr(client,'_post',fake_post)
    result=await client.evaluate('test',[{'role':'user','content':'fatura'}],[client.predicate('billing')])
    assert result['billing'] is True
    assert result['confidence'] == pytest.approx(.98)
    assert captured[0]['model']=='jev-latest'
    assert 'state' in captured[0] and 'input' not in captured[0]
    assert captured[0]['questions']['billing']['type']=='noul'

@pytest.mark.asyncio
async def test_direct_missing_answers_rejected(monkeypatch):
    monkeypatch.setenv('JEV_ENDPOINT','https://api.typesafe.ai/v1/systemone')
    monkeypatch.setattr(client,'_post',lambda body:{'answers':{}})
    with pytest.raises(ValueError):
        await client.evaluate('test',[],[client.predicate('billing')])

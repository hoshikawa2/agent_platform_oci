import asyncio
import json
import sys
from pathlib import Path
import httpx
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from app.orchestrator import AgentGatewayClient, child_session, load_policy, select_target

POLICY = load_policy(HERE / 'config/orchestrator.yaml')
STATE = {'agent_id':'orchestrator','tenant_id':'t','conversation_key':'t:orchestrator:s',
         'sanitized_input':'fatura','context':{'message_id':'m','user_id':'u','business_context':{'customer_key':'c','session_key':'parent','metadata':{'secret':'x'}}}}

def test_routing():
    assert select_target('Minha fatura', POLICY) == 'telecom_contas'
    assert select_target('Devolução', POLICY) == 'retail_orders'
    assert select_target('fatura e pedido', POLICY) is None
    assert select_target('sim', POLICY, 'retail_orders') == 'retail_orders'
    assert select_target('pedido', POLICY, 'telecom_contas') == 'telecom_contas'
    assert select_target('oi', POLICY) is None

def test_isolation():
    assert child_session('t:a:s','a') != child_session('t:a:s','b')
    assert child_session('t:a:s','a') != child_session('u:a:s','a')

def test_native_contract():
    requests=[]
    def handler(req):
        requests.append(req)
        if req.method == 'GET': return httpx.Response(200,json={'ready':True})
        body=json.loads(req.content)
        assert body['agent_id']=='telecom_contas' and body['tenant_id']=='t'
        p=body['payload']; assert p['message']=='fatura' and p['session_id']==p['business_context']['session_key']
        assert p['session_id']!='parent' and 'metadata' not in p['business_context']
        return httpx.Response(200,json={'text':'ok','metadata':{'agent_id':'telecom_contas'}})
    client=AgentGatewayClient(POLICY,httpx.MockTransport(handler))
    assert asyncio.run(client.invoke_agent('telecom_contas',STATE))=='ok'
    assert len(requests)==2

def test_unready_and_no_retry():
    calls=[]
    def handler(req):
        calls.append(req.method)
        return httpx.Response(503,json={'ready':False})
    with pytest.raises(httpx.HTTPStatusError): asyncio.run(AgentGatewayClient(POLICY,httpx.MockTransport(handler)).invoke_agent('telecom_contas',STATE))
    assert calls==['GET']
    calls.clear()
    def timeout(req):
        calls.append(req.method)
        if req.method=='GET': return httpx.Response(200,json={'ready':True})
        raise httpx.ReadTimeout('timeout',request=req)
    with pytest.raises(httpx.ReadTimeout): asyncio.run(AgentGatewayClient(POLICY,httpx.MockTransport(timeout)).invoke_agent('telecom_contas',STATE))
    assert calls==['GET','POST']

def test_reject_recursion():
    with pytest.raises(ValueError): asyncio.run(AgentGatewayClient(POLICY).invoke_agent('orchestrator',STATE))


def test_shared_backend_catalog():
    import yaml
    catalog = yaml.safe_load((HERE / 'config/backends.yaml').read_text())
    assert len(catalog['backends']) == 1
    backend = catalog['backends'][catalog['default_backend']]
    assert backend['url'] == 'http://127.0.0.1:8000'
    assert set(backend['agent_ids']) == set(POLICY['targets'])
    canonical = yaml.safe_load((HERE.parents[1] / 'templates/agent_template_backend/config/agents.yaml').read_text())
    assert set(backend['agent_ids']) <= {p['agent_id'] for p in canonical['agents']}
    assert not (HERE / 'scripts/prepare.py').exists()
    assert (HERE / 'app/main.py').is_file()

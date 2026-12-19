import time
import uuid
import httpx

with httpx.Client(timeout=180) as c:
    for url in ('http://127.0.0.1:8000/ready?agent_id=telecom_contas','http://127.0.0.1:8000/ready?agent_id=retail_orders','http://127.0.0.1:8003/ready','http://127.0.0.1:8010/agents/telecom_contas/readiness','http://127.0.0.1:8010/agents/retail_orders/readiness','http://127.0.0.1:7000/health'):
        for i in range(60):
            try:
                r=c.get(url); r.raise_for_status(); break
            except httpx.HTTPError:
                time.sleep(1)
        else: raise RuntimeError(url)
    for text in ('Quero consultar minha fatura','Quero rastrear meu pedido','Olá'):
        r=c.post('http://127.0.0.1:7000/gateway/message',json={'channel':'web','agent_id':'orchestrator','payload':{'message':text,'session_id':str(uuid.uuid4()),'message_id':str(uuid.uuid4()),'user_id':'demo'}})
        r.raise_for_status(); data=r.json(); assert data.get('ok') and data.get('text'), data
        print(text, '=>', data['text'])
        if text == 'Olá': assert 'Informe um único assunto' in data['text']
        else: assert data.get('metadata',{}).get('route') == 'invoke_agent' and 'Não foi possível confirmar' not in data['text'], data

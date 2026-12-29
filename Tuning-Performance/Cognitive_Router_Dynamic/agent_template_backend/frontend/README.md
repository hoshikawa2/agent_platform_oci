# AI Agent Frontend

O frontend possui dois modos de teste:

- **Agente fixo**: envia `agent_id` explicitamente, por exemplo `telecom_contas`.
- **Enterprise / Cognitive**: não envia `agent_id` no envelope nem no payload. A sessão recebe o prefixo `global:` e o backend fica responsável por resolver a rota.

O painel **Diagnóstico da chamada** mostra o modo enviado, o agente fixado e os metadados de rota retornados pelo backend. Para comprovar uma decisão cognitiva, o backend deve devolver os campos `execution_mode`, `cognitive_protocol` ou um `route_decision` equivalente.

## Teste de roteamento

1. Inicie o backend compatível com roteamento enterprise/cognitivo.
2. Inicie um servidor estático neste diretório, por exemplo `python -m http.server 5173`.
3. Abra `http://localhost:5173`.
4. Selecione **Enterprise / Cognitive**.
5. Envie uma solicitação que combine domínios ou intenções, como `Compare minha fatura com meu plano`.
6. Confira o diagnóstico e os logs do backend. A sessão não deve aparecer como `default:telecom_contas:...` antes da decisão de rota.

Se o backend ainda aplicar um agente padrão quando `agent_id` está ausente, o diagnóstico exibirá essa escolha. Nesse caso, o frontend está correto, mas o endpoint precisa oferecer uma rota enterprise que aceite a mensagem sem agente fixo.

"""Specialize the existing template graph, retaining its API and lifecycle."""
import json
import httpx
from app.workflows.agent_graph import AgentWorkflow
from app.state import AgentState
from app.orchestrator import AgentGatewayClient, load_policy, select_target, matching_targets
from agent_framework.workflows import FrameworkStateGraph, START, END
from agent_framework.checkpoints.langgraph_saver import create_langgraph_checkpointer


class OrchestratorState(AgentState, total=False):
    delegated_agent: str | None
    delegation_status: str
    delegation_message_id: str
    delegation_answer: str


class OrchestratorWorkflow(AgentWorkflow):
    def _build_graph(self):
        self.policy = load_policy()
        self.client = AgentGatewayClient(self.policy)
        graph = FrameworkStateGraph(OrchestratorState)
        for name in ('input_guardrails', 'load_long_term_memory', 'select_agent', 'invoke_agent',
                     'output_guardrails', 'judge', 'persist_long_term_memory', 'persist'):
            graph.add_node(name, self._node(name, getattr(self, name)))
        graph.add_edge(START, 'input_guardrails')
        graph.add_conditional_edges('input_guardrails', self._after_input_guardrails,
                                    {'blocked': 'output_guardrails', 'continue': 'load_long_term_memory'})
        graph.add_edge('load_long_term_memory', 'select_agent')
        graph.add_conditional_edges('select_agent', lambda s: 'invoke' if s.get('delegation_status') == 'selected' else 'skip',
                                    {'invoke': 'invoke_agent', 'skip': 'output_guardrails'})
        graph.add_edge('invoke_agent', 'output_guardrails')
        graph.add_conditional_edges('output_guardrails', lambda s: 'stop' if s.get('blocked') or any(not d.get('allowed', True) for d in s.get('guardrail_decisions', [])) else 'continue',
                                    {'stop': 'persist', 'continue': 'judge'})
        graph.add_edge('judge', 'persist_long_term_memory')
        graph.add_edge('persist_long_term_memory', 'persist')
        graph.add_edge('persist', END)
        return graph.compile(checkpointer=create_langgraph_checkpointer(self.settings))

    async def select_agent(self, state):
        mid = str(state['context']['message_id'])
        if state.get('delegation_message_id') == mid:
            return {'route': 'invoke_agent', 'intent': 'delegate', 'delegation_status': 'replay', 'answer': state.get('delegation_answer') or 'Resultado incerto; consulte o atendimento antes de repetir.'}
        active = state.get('delegated_agent')
        text = state['sanitized_input']
        target = select_target(text, self.policy, active)
        if not target and not active and not matching_targets(text, self.policy) and self.policy['mode'] == 'hybrid':
            try:
                raw = await self.llm.ainvoke([
                    {'role': 'system', 'content': 'Classify only. Return exactly one allowed agent ID or NONE: ' + json.dumps({k:v['description'] for k,v in self.policy['targets'].items()})},
                    {'role': 'user', 'content': text}], profile_name='supervisor')
                candidate = str(getattr(raw, 'content', raw)).strip()
                target = candidate if candidate in self.policy['targets'] else None
            except Exception:
                target = None
        if not target:
            return {'route': 'clarification', 'intent': 'select_agent', 'delegation_status': 'clarification',
                    'answer': 'Informe um único assunto: ' + ', '.join(self.policy['targets']) + '.'}
        return {'route': 'invoke_agent', 'intent': 'delegate', 'delegated_agent': target,
                'delegation_status': 'selected', 'delegation_message_id': mid, 'delegation_answer': ''}

    async def invoke_agent(self, state):
        target = state['delegated_agent']
        try:
            answer = await self.client.invoke_agent(target, state)
            status = 'returned'
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError):
            answer = 'Não foi possível confirmar o resultado do agente. Não repita a operação sem verificar seu estado.'
            status = 'uncertain'
        await self.telemetry.event('orchestrator.delegation', {'session_id': state['conversation_key'], 'target': target, 'status': status, 'message_id': state['delegation_message_id']})
        return {'answer': answer, 'delegation_answer': answer, 'delegation_status': status}

    async def ainvoke(self, state):
        # Reset turn-local values, preserve child binding and replay fields in checkpoint.
        return await super().ainvoke({**state, 'blocked': False, 'answer': '', 'final_answer': '',
                                      'output_guardrails_already_applied': False, 'guardrail_decisions': [], 'judge_results': []})

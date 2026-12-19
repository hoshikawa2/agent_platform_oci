"""Business orchestration policy and native Agent Gateway client (no core changes)."""
import hashlib
import os
import re
import unicodedata
from pathlib import Path

import httpx
import yaml


def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(c))


def load_policy(path=None):
    policy = yaml.safe_load(Path(path or os.environ.get('ORCHESTRATOR_POLICY', 'config/orchestrator.yaml')).read_text())
    targets = policy['targets']
    if not targets or 'orchestrator' in targets or any(not re.fullmatch(r'[\w-]+', k) for k in targets):
        raise ValueError('Invalid target allowlist')
    if policy.get('mode') not in ('deterministic', 'hybrid'):
        raise ValueError('Invalid routing mode')
    return policy


def select_target(text, policy, active=None):
    """A bound session never changes child automatically; ambiguity fails closed."""
    if active:
        return active if active in policy['targets'] else None
    matches = matching_targets(text, policy)
    return matches[0] if len(matches) == 1 else None


def matching_targets(text, policy):
    text = normalized(text)
    return [key for key, spec in policy['targets'].items()
               if any(re.search(r'(?<!\w)' + re.escape(normalized(word)) + r'(?!\w)', text)
                      for word in spec['keywords'])]


def child_session(parent, target):
    return 'delegated-' + hashlib.sha256(f'{parent}\0{target}'.encode()).hexdigest()[:40]


class AgentGatewayClient:
    """Fixed endpoint, explicit allowlist, readiness and no automatic POST retry."""
    def __init__(self, policy, transport=None):
        self.policy = policy
        self.url = os.environ.get('AGENT_GATEWAY_URL', 'http://127.0.0.1:8010').rstrip('/')
        self.timeout = float(os.environ.get('ORCHESTRATOR_TIMEOUT_SECONDS', '150'))
        self.transport = transport
        self.headers = {}
        if os.environ.get('AGENT_GATEWAY_TOKEN'):
            self.headers['Authorization'] = 'Bearer ' + os.environ['AGENT_GATEWAY_TOKEN']

    async def invoke_agent(self, target, state):
        if target not in self.policy['targets'] or target == state.get('agent_id'):
            raise ValueError('Target not allowed')
        ctx = state['context']
        session = child_session(state['conversation_key'], target)
        mid = str(ctx['message_id'])
        keys = ctx.get('business_context') or {}
        # No parent session key, arbitrary metadata, history or confirmation state.
        bc = {k: keys[k] for k in ('customer_key','contract_key','account_key','resource_key','interaction_key') if keys.get(k)}
        bc['session_key'] = session
        payload = {'message': state['sanitized_input'], 'session_id': session,
                   'session_key': session, 'message_id': hashlib.sha256(f'{session}\0{mid}'.encode()).hexdigest(),
                   'user_id': ctx.get('user_id'), 'business_context': bc,
                   'metadata': {'parent_message_id': mid, 'delegation_source': 'orchestrator'}}
        async with httpx.AsyncClient(timeout=self.timeout, headers=self.headers, transport=self.transport) as client:
            ready = await client.get(f'{self.url}/agents/{target}/readiness')
            ready.raise_for_status()
            if ready.json().get('ready') is not True:
                raise RuntimeError('Child not ready')
            response = await client.post(f'{self.url}/gateway/message', json={
                'channel': 'web', 'tenant_id': state['tenant_id'], 'agent_id': target, 'payload': payload})
            response.raise_for_status()
            data = response.json()
            if not isinstance(data.get('text'), str) or not data['text'].strip():
                raise RuntimeError('Invalid child response')
            if data.get('metadata', {}).get('agent_id') != target:
                raise RuntimeError('Unexpected child identity')
            return data['text']

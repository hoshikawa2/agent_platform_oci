"""Regression: each template must register its domain actions on agent import."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = [
    'templates/agent_template_backend',
    'templates/agent_template_backend_en',
    'Tuning-Performance/Transaction_Evidence/agent_template_backend',
    'Tuning-Performance/Transaction_Pre_Validation/agent_template_backend',
    'Tuning-Performance/Authentication/agent_template_backend_authentication',
    'Tuning-Performance/Deterministic_Transactional_Workflow/agent_template_backend',
]

# Each template exposes the same top-level `app` package. A fresh interpreter
# models its production startup without leaking registered actions from others.
CHECK = r'''
import asyncio
from pathlib import Path
import yaml
from agent_framework.workflows import (
    DEFAULT_WORKFLOW_ACTIONS, FileWorkflowRepository,
    WorkflowRuntime, WorkflowToolExecutor,
)

# Do not import app.workflow_actions directly: exercise the real agent import.
from app.agents.support_agent import SupportAgent

repo = FileWorkflowRepository(Path('workflows'))
for marker in repo.root.glob('*.active.yaml'):
    definition = repo.get_active(marker.name.removesuffix('.active.yaml'))
    for node in definition.nodes:
        if node.action != 'mcp_tool':
            assert callable(DEFAULT_WORKFLOW_ACTIONS.get(node.action))
        if node.compensation and node.compensation.action != 'mcp_tool':
            assert callable(DEFAULT_WORKFLOW_ACTIONS.get(node.compensation.action))

async def run():
    runtime = WorkflowRuntime(repo, allow_deterministic_fallback=True)
    executor = WorkflowToolExecutor(runtime)
    policies = yaml.safe_load(Path('config/tool_policies.yaml').read_text(encoding='utf-8'))
    policy = policies['tool_policies']['solicitar_devolucao']
    result = await executor.execute_from_policy(
        tool_name='solicitar_devolucao',
        arguments={'order_id': 'PED-1001', 'reason': 'desisti', 'confirmed': True},
        policy=policy,
    )
    assert result['status'] == 'COMPLETED', result.get('error')
    assert result['output']['validar_pedido']['valid'] is True
    assert result['output']['registrar_devolucao'] == {
        'protocol': 'DEV-PED-1001', 'status': 'REQUESTED',
    }
    rejected = await runtime.arun('devolucao_pedido', {'order_id': '', 'reason': 'desisti'})
    assert rejected.output['validar_pedido']['valid'] is False
    assert 'registrar_devolucao' not in rejected.output

asyncio.run(run())
'''


@pytest.mark.parametrize('template', TEMPLATES)
def test_template_registers_and_executes_devolucao_workflow(template):
    root = ROOT / template
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'libs/agent_framework/src'), str(root)])
    result = subprocess.run(
        [sys.executable, '-c', CHECK], cwd=root, env=env,
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr

from __future__ import annotations

from agent_framework.runtime import (
    AgentRuntimeMixin as FrameworkAgentRuntimeMixin,
    MessageBuilder,
    RuntimeContext,
)

# Registra as actions de domínio do exemplo. A execução de workflows e Saga
# permanece centralizada no AgentRuntimeMixin do framework.
import app.workflow_actions  # noqa: F401


class AgentRuntimeMixin(FrameworkAgentRuntimeMixin):
    """Compatibilidade do exemplo com a apresentação local de devolução."""

    def build_direct_mcp_answer(
        self,
        state: dict,
        tool_results: list[dict],
        *,
        agent_label: str,
    ) -> str | None:
        for result in tool_results or []:
            if result.get("execution_mode") not in {"workflow", "saga"} or not result.get("ok"):
                continue
            nodes = result.get("data") or {}
            registration = nodes.get("registrar_devolucao") or {}
            protocol = registration.get("protocol")
            status = registration.get("status")
            if protocol:
                return (
                    f"[{agent_label}] Devolução registrada com sucesso. "
                    f"Protocolo {protocol}, status {status}. "
                    f"Execução do workflow: {result.get('workflow_execution_id')}."
                )
        return super().build_direct_mcp_answer(state, tool_results, agent_label=agent_label)


__all__ = ["AgentRuntimeMixin", "MessageBuilder", "RuntimeContext"]

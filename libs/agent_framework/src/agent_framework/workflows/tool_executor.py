from __future__ import annotations

from typing import Any

from .runtime import WorkflowRuntime


class WorkflowToolExecutor:
    """Ponte entre `tool_policies.yaml` e o runtime determinístico."""

    def __init__(self, workflow_runtime: WorkflowRuntime):
        self.workflow_runtime = workflow_runtime

    async def execute_from_policy(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        policy: dict[str, Any],
        runtime_context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        execution = dict(policy.get("execution") or {})
        mode = execution.get("mode", "direct_tool")
        if mode not in {"workflow", "saga"}:
            return None
        workflow_name = execution.get("workflow") or tool_name
        configured_version = execution.get("version", "active")
        version = None if configured_version == "active" else int(configured_version)
        if mode == "saga":
            definition = (
                self.workflow_runtime.repository.get_version(workflow_name, version)
                if version is not None
                else self.workflow_runtime.repository.get_active(workflow_name)
            )
            if not definition.saga or not definition.saga.enabled:
                raise ValueError(
                    f"A policy da tool '{tool_name}' seleciona saga, mas o workflow "
                    f"'{workflow_name}' não declara saga.enabled: true"
                )
            if policy.get("operation_type") != "transactional" or not policy.get("require_confirmation"):
                raise ValueError("Uma Saga exige uma tool lógica transactional com confirmação obrigatória")
            if arguments.get("confirmed") is not True:
                raise PermissionError("A Saga só pode iniciar após confirmação explícita")
            self._validate_saga_mcp_tools(definition)
        result = await self.workflow_runtime.arun(
            workflow_name,
            arguments,
            version=version,
            execution_id=arguments.get("workflow_execution_id"),
            runtime_context={
                **dict(runtime_context or {}),
                "workflow_authorization": {"confirmed": arguments.get("confirmed") is True},
            },
        )
        return result.model_dump()

    def _validate_saga_mcp_tools(self, definition: Any) -> None:
        """Fail closed when a Saga references an MCP tool outside its policy."""
        router = self.workflow_runtime.mcp_tool_router
        mcp_calls: list[tuple[str, str, bool, bool]] = []
        for node in definition.nodes:
            if node.action == "mcp_tool":
                mcp_calls.append((node.input["tool_name"], node.id, bool(node.side_effect), False))
            if node.compensation and node.compensation.action == "mcp_tool":
                mcp_calls.append((node.compensation.input["tool_name"], f"{node.id}.compensation", True, True))
        if mcp_calls and router is None:
            raise RuntimeError("A Saga declara actions mcp_tool, mas WorkflowRuntime não recebeu MCP Tool Router")
        for tool_name, step_id, side_effect, is_compensation in mcp_calls:
            tool = router.registry.get_tool(tool_name)
            if tool is None:
                raise ValueError(f"Tool MCP '{tool_name}' da etapa '{step_id}' não está ativa no catálogo")
            tool_policy = router.resolve_execution_policy(tool_name, {})
            operation_type = str(tool_policy.get("operation_type") or "read_only")
            if is_compensation:
                if operation_type != "internal" or tool_policy.get("require_confirmation"):
                    raise ValueError(
                        f"Tool compensatória '{tool_name}' deve ter operation_type: internal e não exigir confirmação"
                    )
            elif side_effect and operation_type not in {"transactional", "internal"}:
                raise ValueError(
                    f"Tool de escrita '{tool_name}' da etapa Saga '{step_id}' deve ser transactional ou internal"
                )

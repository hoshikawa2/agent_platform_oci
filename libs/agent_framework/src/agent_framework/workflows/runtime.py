from __future__ import annotations

import inspect
import hashlib
import logging
import traceback
from copy import deepcopy
from typing import Any
from uuid import uuid4

from .models import WorkflowDefinition, WorkflowNode, WorkflowPause, WorkflowRunResult
from .registry import DEFAULT_WORKFLOW_ACTIONS, WorkflowActionRegistry
from .repository import FileWorkflowRepository

logger = logging.getLogger(__name__)


def _resolve(path: Any, state: dict[str, Any]) -> Any:
    if not isinstance(path, str) or not path.startswith("$."):
        return path
    value: Any = state
    for part in path[2:].split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _render(value: Any, state: dict[str, Any]) -> Any:
    if isinstance(value, str):
        return _resolve(value, state)
    if isinstance(value, dict):
        return {k: _render(v, state) for k, v in value.items()}
    if isinstance(value, list):
        return [_render(v, state) for v in value]
    return value


def _condition_value(value: Any, state: dict[str, Any]) -> Any:
    if isinstance(value, str) and value.startswith("$."):
        return _resolve(value, state)
    return value


def _matches(condition: dict[str, Any] | None, state: dict[str, Any]) -> bool:
    """Evaluate both framework and legacy/TIM workflow condition syntaxes."""
    if not condition:
        return True
    if "all" in condition:
        return all(_matches(item, state) for item in condition["all"])
    if "any" in condition:
        return any(_matches(item, state) for item in condition["any"])
    if "not" in condition:
        return not _matches(condition["not"], state)
    if "eq" in condition:
        left, right = condition["eq"]
        return _condition_value(left, state) == _condition_value(right, state)
    if "neq" in condition:
        left, right = condition["neq"]
        return _condition_value(left, state) != _condition_value(right, state)
    if "exists" in condition and isinstance(condition["exists"], str):
        return _resolve(condition["exists"], state) is not None

    actual = _resolve(str(condition.get("path", "")), state)
    if "equals" in condition:
        return actual == condition["equals"]
    if "not_equals" in condition:
        return actual != condition["not_equals"]
    if "exists" in condition:
        return (actual is not None) is bool(condition["exists"])
    if "in" in condition:
        return actual in condition["in"]
    raise ValueError(f"Condição não suportada: {condition}")


def _normalize_resume(value: Any, pause: WorkflowPause) -> Any:
    expected = pause.expected_input
    if expected is None:
        return value
    normalized = value
    if isinstance(value, str):
        if expected.normalize == "upper_strip":
            normalized = value.strip().upper()
        elif expected.normalize == "lower_strip":
            normalized = value.strip().lower()
        elif expected.normalize == "strip":
            normalized = value.strip()
    if expected.allowed_values and normalized not in expected.allowed_values:
        raise ValueError(
            f"Entrada de retomada inválida para '{expected.key}': {normalized!r}; "
            f"esperado um de {expected.allowed_values!r}"
        )
    return normalized


def _type_shape(value: Any, *, depth: int = 0, max_depth: int = 4) -> Any:
    """Return a value-free type map suitable for runtime diagnostics.

    We intentionally do not serialize values here: RunnableConfig may contain
    process-local LangGraph objects and customer/business data.  The diagnostic
    only exposes keys, container sizes and Python type names.
    """
    if depth >= max_depth:
        return {"type": type(value).__name__}
    if isinstance(value, dict):
        return {
            "type": "dict",
            "size": len(value),
            "keys": {str(k): _type_shape(v, depth=depth + 1, max_depth=max_depth) for k, v in value.items()},
        }
    if isinstance(value, (list, tuple)):
        sample = list(value[:5]) if isinstance(value, tuple) else value[:5]
        return {
            "type": type(value).__name__,
            "size": len(value),
            "items": [_type_shape(v, depth=depth + 1, max_depth=max_depth) for v in sample],
        }
    return {"type": type(value).__name__}


def _runtime_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    try:
        from importlib.metadata import version

        for package in ("langgraph", "langgraph-checkpoint", "langchain-core"):
            try:
                versions[package] = version(package)
            except Exception:
                pass
    except Exception:
        pass
    return versions


def _exception_details(exc: Exception, *, runtime_context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Preserve structured error facts plus a traceback for workflow runtime failures."""
    details: dict[str, Any] = {
        "type": type(exc).__name__,
        "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
    }
    if runtime_context:
        details["runtime_diagnostics"] = runtime_context
    for attr in ("status_code", "body", "attempts", "code", "metadata"):
        value = getattr(exc, attr, None)
        if value not in (None, "", [], {}):
            details[attr] = value
    return details


class WorkflowRuntime:
    """Executor determinístico genérico; LangGraph é detalhe interno do framework.

    Pause/resume é implementado com ``langgraph.types.interrupt`` em um nó
    separado do action node. Isso é importante: uma retomada nunca reexecuta a
    action anterior (que pode ter efeitos externos).
    """

    def __init__(
        self,
        repository: FileWorkflowRepository,
        *,
        actions: WorkflowActionRegistry | None = None,
        mcp_tool_router: Any | None = None,
        checkpointer: Any | None = None,
        telemetry: Any | None = None,
        allow_deterministic_fallback: bool = False,
    ) -> None:
        self.repository = repository
        self.actions = actions or DEFAULT_WORKFLOW_ACTIONS
        self.mcp_tool_router = mcp_tool_router
        self.checkpointer = checkpointer
        self.telemetry = telemetry
        self.allow_deterministic_fallback = bool(allow_deterministic_fallback)
        self._compiled: dict[tuple[str, int], Any] = {}
        self._fallback_paused: dict[str, dict[str, Any]] = {}

    def _runtime_diagnostics(self, *, graph: Any | None, config: dict[str, Any], phase: str) -> dict[str, Any]:
        return {
            "phase": phase,
            "config_shape": _type_shape(config),
            "graph_type": type(graph).__name__ if graph is not None else None,
            "checkpointer_type": type(self.checkpointer).__name__ if self.checkpointer is not None else None,
            "versions": _runtime_versions(),
        }

    def _outgoing(self, definition: WorkflowDefinition) -> dict[str, list[Any]]:
        outgoing: dict[str, list[Any]] = {}
        for edge in definition.edges:
            outgoing.setdefault(edge.source, []).append(edge)
        for edges in outgoing.values():
            edges.sort(key=lambda e: e.priority)
        return outgoing

    def _next_node(self, source: str, state: dict[str, Any], outgoing: dict[str, list[Any]]) -> str | None:
        edges = outgoing.get(source, [])
        if not edges:
            return None
        for edge in edges:
            if _matches(edge.when, state):
                return None if edge.target in {"END", "__end__"} else edge.target
        raise RuntimeError("Nenhuma transição do workflow correspondeu ao estado")

    @staticmethod
    def _saga_enabled(definition: WorkflowDefinition) -> bool:
        return bool(definition.saga and definition.saga.enabled)

    @staticmethod
    def _saga_step_key(state: dict[str, Any], step_id: str, phase: str) -> str:
        raw = f"{state.get('execution_id')}:{state.get('workflow_name')}:{state.get('workflow_version')}:{step_id}:{phase}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _begin_saga_step(self, state: dict[str, Any], node: WorkflowNode) -> None:
        saga = state.setdefault("saga", {})
        saga.setdefault("status", "RUNNING")
        saga.setdefault("completed_steps", [])
        saga.setdefault("compensation_trace", [])
        saga.setdefault("compensation_errors", [])
        saga["current_step"] = {
            "step_id": node.id,
            "idempotency_key": self._saga_step_key(state, node.id, "forward"),
        }

    def _complete_saga_step(self, state: dict[str, Any], node: WorkflowNode) -> None:
        if not self._saga_enabled_from_state(state) or not node.compensation:
            return
        completed = state.setdefault("saga", {}).setdefault("completed_steps", [])
        if node.id not in completed:
            completed.append(node.id)

    @staticmethod
    def _saga_enabled_from_state(state: dict[str, Any]) -> bool:
        return isinstance(state.get("saga"), dict) and bool(state["saga"].get("enabled"))

    def _fail_saga_step(self, state: dict[str, Any], node: WorkflowNode, error: str) -> dict[str, Any]:
        saga = state.setdefault("saga", {})
        saga.update({"status": "ROLLING_BACK", "failed_step": node.id, "error": error})
        state.setdefault("trace", []).append({"node": node.id, "status": "FAILED", "error": error})
        state["current_node"] = node.id
        return state

    async def _compensate_saga(self, definition: WorkflowDefinition, state: dict[str, Any]) -> dict[str, Any]:
        saga = state.setdefault("saga", {})
        by_id = {node.id: node for node in definition.nodes}
        completed = list(saga.get("completed_steps") or [])
        for step_id in reversed(completed):
            node = by_id.get(step_id)
            compensation = node.compensation if node else None
            if compensation is None:
                continue
            saga["current_compensation"] = {
                "step_id": step_id,
                "idempotency_key": self._saga_step_key(state, step_id, "compensate"),
            }
            attempts = compensation.retry + 1
            last_error: Exception | None = None
            for attempt in range(1, attempts + 1):
                try:
                    params = _render(compensation.input, state)
                    result = await self._invoke_action(compensation.action, params, state)
                    if not isinstance(result, dict):
                        raise TypeError(f"Compensation {compensation.action} deve retornar dict")
                    if result.get("ok") is False:
                        raise RuntimeError(str(result.get("error") or "compensação retornou ok=false"))
                    saga.setdefault("compensation_trace", []).append({
                        "step_id": step_id, "action": compensation.action,
                        "attempt": attempt, "status": "COMPENSATED",
                    })
                    state.setdefault("trace", []).append({
                        "node": step_id, "action": compensation.action,
                        "attempt": attempt, "status": "COMPENSATED",
                    })
                    break
                except Exception as exc:
                    last_error = exc
            else:
                message = str(last_error or "falha de compensação")
                saga.setdefault("compensation_errors", []).append({"step_id": step_id, "error": message})
                saga.setdefault("compensation_trace", []).append({
                    "step_id": step_id, "action": compensation.action,
                    "attempts": attempts, "status": "COMPENSATION_FAILED", "error": message,
                })
                state.setdefault("trace", []).append({
                    "node": step_id, "action": compensation.action,
                    "attempts": attempts, "status": "COMPENSATION_FAILED", "error": message,
                })
        saga["current_compensation"] = None
        saga["status"] = "COMPENSATION_FAILED" if saga.get("compensation_errors") else "COMPENSATED"
        state["current_node"] = "__saga_compensate"
        return state

    async def _invoke_action(self, action_name: str, params: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        """Run a registered domain action or the framework-owned MCP action."""
        if action_name != "mcp_tool":
            action = self.actions.get(action_name)
            result = action(params, state)
            if inspect.isawaitable(result):
                result = await result
            if not isinstance(result, dict):
                raise TypeError(f"Action {action_name} deve retornar dict")
            return result

        if self.mcp_tool_router is None:
            raise RuntimeError("Action mcp_tool exige um MCP Tool Router no WorkflowRuntime")
        tool_name = str(params.get("tool_name") or "").strip()
        arguments = params.get("arguments")
        if not tool_name or not isinstance(arguments, dict):
            raise ValueError("Action mcp_tool exige tool_name estático e arguments object")
        call_arguments = dict(arguments)
        policy = self.mcp_tool_router.resolve_execution_policy(tool_name, call_arguments)
        context = state.get("runtime_context") if isinstance(state.get("runtime_context"), dict) else {}
        if policy.get("require_confirmation") and call_arguments.get("confirmed") is not True:
            authorization = context.get("workflow_authorization") if isinstance(context, dict) else {}
            if not isinstance(authorization, dict) or authorization.get("confirmed") is not True:
                raise PermissionError(
                    f"MCP workflow action '{tool_name}' exige confirmação explícita"
                )
            # The enclosing transactional workflow is invoked only after the
            # user's explicit confirmation; nested MCP calls use that authority.
            call_arguments["confirmed"] = True
        result = await self.mcp_tool_router.call(
            tool_name,
            call_arguments,
            business_context=context.get("business_context") or {},
            original_context=context.get("original_context") or {},
        )
        if hasattr(result, "model_dump"):
            return result.model_dump(mode="json")
        return dict(result)

    async def _execute_action_fallback(self, node: Any, state: dict[str, Any]) -> dict[str, Any]:
        if self._saga_enabled_from_state(state):
            self._begin_saga_step(state, node)
        params = _render(node.input, state)
        attempts = node.retry + 1
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                result = await self._invoke_action(node.action, params, state)
                if self._saga_enabled_from_state(state) and result.get("ok") is False:
                    return self._fail_saga_step(state, node, str(result.get("error") or "action retornou ok=false"))
                updated = deepcopy(state)
                updated.setdefault("nodes", {})[node.id] = result
                updated.setdefault("vars", {})[node.id] = result
                updated["output"] = result
                updated["current_node"] = node.id
                updated.setdefault("trace", []).append({
                    "node": node.id,
                    "action": node.action,
                    "attempt": attempt,
                    "status": "COMPLETED",
                })
                self._complete_saga_step(updated, node)
                return updated
            except Exception as exc:
                last_error = exc
        assert last_error is not None
        if self._saga_enabled_from_state(state):
            return self._fail_saga_step(state, node, str(last_error))
        raise last_error

    async def _run_fallback(
        self,
        definition: WorkflowDefinition,
        state: dict[str, Any],
        *,
        start_node: str,
        execution_id: str,
    ) -> WorkflowRunResult:
        """Deterministic offline test backend.

        This backend is deliberately opt-in and never selected in production by
        default.  It exercises the framework DSL/actions/branching/pause-resume
        when the external LangGraph package cannot be installed in a restricted
        build environment.
        """
        outgoing = self._outgoing(definition)
        by_id = {node.id: node for node in definition.nodes}
        current: str | None = start_node
        try:
            while current is not None:
                node = by_id[current]
                state = await self._execute_action_fallback(node, state)
                if state.get("saga", {}).get("status") == "ROLLING_BACK":
                    state = await self._compensate_saga(definition, state)
                    return self._failed_saga_result(definition, execution_id, state)
                pause = node.pause if node.pause and node.pause.enabled else None
                if pause and (pause.when is None or _matches(pause.when, state)):
                    prompt = _resolve(pause.return_from, state)
                    expected = pause.expected_input
                    descriptor = {
                        "node": node.id,
                        "prompt": prompt,
                        "expected_input": expected.model_dump() if expected else None,
                        "resume_from": pause.resume_from,
                    }
                    self._fallback_paused[execution_id] = {
                        "definition": definition,
                        "state": deepcopy(state),
                        "pause": pause,
                        "next": pause.resume_from or self._next_node(node.id, state, outgoing),
                    }
                    return WorkflowRunResult(
                        execution_id=execution_id,
                        workflow_name=definition.name,
                        workflow_version=definition.version,
                        status="PAUSED",
                        output=dict(state.get("nodes") or {}),
                        state=state,
                        pause=descriptor,
                        trace=list(state.get("trace") or []),
                    )
                current = self._next_node(node.id, state, outgoing)
            return self._result_from_state(definition, execution_id, state)
        except Exception as exc:
            return WorkflowRunResult(
                execution_id=execution_id,
                workflow_name=definition.name,
                workflow_version=definition.version,
                status="FAILED",
                error=str(exc),
                error_details=_exception_details(exc),
                output=dict(state.get("nodes") or {}),
                state=state,
                trace=list(state.get("trace") or []),
            )

    async def _resume_fallback(
        self,
        name: str,
        execution_id: str,
        resume_value: Any,
        *,
        version: int | None = None,
    ) -> WorkflowRunResult:
        saved = self._fallback_paused.pop(execution_id, None)
        if not saved:
            definition = self.repository.get_version(name, version) if version else self.repository.get_active(name)
            return WorkflowRunResult(
                execution_id=execution_id,
                workflow_name=definition.name,
                workflow_version=definition.version,
                status="FAILED",
                error="workflow pausado não encontrado",
                state={},
            )
        definition = saved["definition"]
        state = deepcopy(saved["state"])
        pause = saved["pause"]
        expected = pause.expected_input
        if expected:
            value = resume_value.get(expected.key) if isinstance(resume_value, dict) and expected.key in resume_value else resume_value
            state.setdefault("input", {})[expected.key] = _normalize_resume(value, pause)
        elif isinstance(resume_value, dict):
            state.setdefault("input", {}).update(resume_value)
        else:
            state.setdefault("input", {})["resume_value"] = resume_value
        state["pause"] = None
        # Keep parity with LangGraph trace semantics: resume is technical, not a business action.
        state.setdefault("trace", []).append({
            "node": state.get("current_node"),
            "action": "pause_resume",
            "status": "RESUMED",
        })
        next_node = saved.get("next")
        if next_node is None:
            return self._result_from_state(definition, execution_id, state)
        return await self._run_fallback(definition, state, start_node=next_node, execution_id=execution_id)

    def _compile(self, definition: WorkflowDefinition):
        try:
            from langgraph.graph import END, StateGraph
            from langgraph.types import interrupt
        except ModuleNotFoundError as exc:
            raise ModuleNotFoundError(
                "langgraph não está instalado; instale as dependências do agent-framework para habilitar workflows"
            ) from exc

        key = (definition.name, definition.version)
        if key in self._compiled:
            return self._compiled[key]

        outgoing: dict[str, list[Any]] = {}
        for edge in definition.edges:
            outgoing.setdefault(edge.source, []).append(edge)
        for edges in outgoing.values():
            edges.sort(key=lambda e: e.priority)

        builder = StateGraph(dict)
        saga_enabled = self._saga_enabled(definition)
        saga_compensation_node = "__saga_compensate"

        def add_normal_routing(source: str, edges: list[Any]) -> None:
            if not edges and not saga_enabled:
                builder.add_edge(source, END)
            elif len(edges) == 1 and not edges[0].when and not saga_enabled:
                builder.add_edge(source, END if edges[0].target in {"END", "__end__"} else edges[0].target)
            else:
                def route(state: dict[str, Any], *, _edges=tuple(edges)) -> str:
                    if saga_enabled and (state.get("saga") or {}).get("status") == "ROLLING_BACK":
                        return saga_compensation_node
                    if not _edges:
                        return "__end__"
                    for edge in _edges:
                        if _matches(edge.when, state):
                            return "__end__" if edge.target in {"END", "__end__"} else edge.target
                    raise RuntimeError("Nenhuma transição do workflow correspondeu ao estado")
                targets = {"__end__": END}
                targets.update({e.target: e.target for e in edges if e.target not in {"END", "__end__"}})
                if saga_enabled:
                    targets[saga_compensation_node] = saga_compensation_node
                builder.add_conditional_edges(source, route, targets)

        for node in definition.nodes:
            if node.action != "mcp_tool":
                self.actions.get(node.action)

            async def execute(state: dict[str, Any], *, _node=node):
                if saga_enabled:
                    updated_start = deepcopy(state)
                    updated_start.setdefault("saga", {}).update({"enabled": True})
                    self._begin_saga_step(updated_start, _node)
                    state = updated_start
                params = _render(_node.input, state)
                attempts = _node.retry + 1
                last_error: Exception | None = None
                for attempt in range(1, attempts + 1):
                    try:
                        result = await self._invoke_action(_node.action, params, state)
                        if saga_enabled and result.get("ok") is False:
                            return self._fail_saga_step(state, _node, str(result.get("error") or "action retornou ok=false"))
                        updated = deepcopy(state)
                        updated.setdefault("nodes", {})[_node.id] = result
                        updated.setdefault("vars", {})[_node.id] = result
                        updated["output"] = result
                        updated["current_node"] = _node.id
                        updated.setdefault("trace", []).append({
                            "node": _node.id,
                            "action": _node.action,
                            "attempt": attempt,
                            "status": "COMPLETED",
                        })
                        if saga_enabled:
                            self._complete_saga_step(updated, _node)
                        return updated
                    except Exception as exc:
                        last_error = exc
                assert last_error is not None
                if saga_enabled:
                    return self._fail_saga_step(state, _node, str(last_error))
                raise last_error

            builder.add_node(node.id, execute)
            edges = outgoing.get(node.id, [])
            pause = node.pause if node.pause and node.pause.enabled else None
            if pause:
                pause_id = f"{node.id}__pause"

                def should_pause(state: dict[str, Any], *, _pause=pause) -> str:
                    if saga_enabled and (state.get("saga") or {}).get("status") == "ROLLING_BACK":
                        return "rollback"
                    if _pause.when is None or _matches(_pause.when, state):
                        return "pause"
                    return "continue"

                async def pause_node(state: dict[str, Any], *, _node=node, _pause=pause):
                    prompt = _resolve(_pause.return_from, state)
                    expected = _pause.expected_input
                    descriptor = {
                        "node": _node.id,
                        "prompt": prompt,
                        "expected_input": expected.model_dump() if expected else None,
                        "resume_from": _pause.resume_from,
                    }
                    resumed = interrupt(descriptor)
                    updated = deepcopy(state)
                    if expected:
                        value = resumed.get(expected.key) if isinstance(resumed, dict) and expected.key in resumed else resumed
                        updated.setdefault("input", {})[expected.key] = _normalize_resume(value, _pause)
                    elif isinstance(resumed, dict):
                        updated.setdefault("input", {}).update(resumed)
                    else:
                        updated.setdefault("input", {})["resume_value"] = resumed
                    updated["pause"] = None
                    updated.setdefault("trace", []).append({
                        "node": _node.id,
                        "action": "pause_resume",
                        "status": "RESUMED",
                    })
                    return updated

                builder.add_node(pause_id, pause_node)
                builder.add_conditional_edges(
                    node.id,
                    should_pause,
                    {"pause": pause_id, "continue": f"{node.id}__continue", **({"rollback": saga_compensation_node} if saga_enabled else {})},
                )
                # tiny pass-through node lets us attach the original routing only once
                continue_id = f"{node.id}__continue"
                builder.add_node(continue_id, lambda state: state)
                add_normal_routing(continue_id, edges)

                if pause.resume_from:
                    builder.add_edge(pause_id, pause.resume_from)
                else:
                    add_normal_routing(pause_id, edges)
            else:
                add_normal_routing(node.id, edges)

        if saga_enabled:
            async def compensate(state: dict[str, Any]) -> dict[str, Any]:
                return await self._compensate_saga(definition, deepcopy(state))
            builder.add_node(saga_compensation_node, compensate)
            builder.add_edge(saga_compensation_node, END)

        builder.set_entry_point(definition.start)
        graph = builder.compile(checkpointer=self.checkpointer)
        self._compiled[key] = graph
        return graph

    def _snapshot_interrupts(self, snapshot: Any) -> list[Any]:
        """Return real LangGraph interrupt payloads from a durable snapshot.

        ``snapshot.next`` only means that LangGraph still exposes pending graph
        work.  It is *not* proof that execution is waiting for user input.
        Pause semantics belong exclusively to real ``interrupt()`` payloads.

        LangGraph/checkpointer versions expose durable interrupts in more than
        one shape.  Newer snapshots normally attach them to ``task.interrupts``;
        other supported versions persist them in ``snapshot.values`` under the
        reserved ``__interrupt__`` key.  Accept both representations so a real
        pause is never mistaken for generic pending work and failed closed.
        """
        interrupts: list[Any] = []

        def append_interrupt(item: Any) -> None:
            if isinstance(item, dict) and "value" in item:
                value = item.get("value")
            else:
                value = getattr(item, "value", item)
            # Avoid duplicating the same payload when a LangGraph version
            # exposes it through both task metadata and durable state values.
            if value not in interrupts:
                interrupts.append(value)

        for task in getattr(snapshot, "tasks", ()) or ():
            for item in getattr(task, "interrupts", ()) or ():
                append_interrupt(item)

        # Compatibility with LangGraph/checkpointer snapshots where interrupts
        # are durable state values instead of task metadata. This is the shape
        # observed with pause nodes such as ``formatar__pause``.
        values = getattr(snapshot, "values", None)
        if isinstance(values, dict):
            persisted = values.get("__interrupt__")
            if isinstance(persisted, (list, tuple)):
                for item in persisted:
                    append_interrupt(item)
            elif persisted is not None:
                append_interrupt(persisted)

        # Be tolerant of versions/adapters that expose a top-level collection.
        for item in getattr(snapshot, "interrupts", ()) or ():
            append_interrupt(item)

        return interrupts

    def _is_structurally_terminal(self, definition: WorkflowDefinition, state: dict[str, Any]) -> bool:
        """Return True when the current completed node has an active edge to END.

        This intentionally evaluates the workflow definition rather than relying
        on ``snapshot.next``.  Some LangGraph/checkpointer combinations may leave
        a truthy ``next`` after the final action node has already completed.
        """
        current_node = state.get("current_node")
        saga = state.get("saga") or {}
        if current_node == "__saga_compensate" and saga.get("status") in {"COMPENSATED", "COMPENSATION_FAILED"}:
            return True
        if not isinstance(current_node, str) or not current_node:
            return False
        for edge in self._outgoing(definition).get(current_node, []):
            if _matches(edge.when, state):
                return edge.target in {"END", "__end__"}
        return False

    def _result_from_state(self, definition: WorkflowDefinition, eid: str, state: dict[str, Any]) -> WorkflowRunResult:
        result_state = deepcopy(state)
        saga = result_state.get("saga")
        if self._saga_enabled(definition) and isinstance(saga, dict) and saga.get("status") == "RUNNING":
            saga["status"] = "SUCCEEDED"
        if self._saga_enabled(definition) and isinstance(saga, dict) and saga.get("status") in {"COMPENSATED", "COMPENSATION_FAILED"}:
            return self._failed_saga_result(definition, eid, result_state)
        return WorkflowRunResult(
            execution_id=eid,
            workflow_name=definition.name,
            workflow_version=definition.version,
            status="COMPLETED",
            output=dict(state.get("nodes") or {}),
            state=result_state,
            trace=list(result_state.get("trace") or []),
        )

    def _failed_saga_result(self, definition: WorkflowDefinition, eid: str, state: dict[str, Any]) -> WorkflowRunResult:
        saga = state.get("saga") or {}
        return WorkflowRunResult(
            execution_id=eid,
            workflow_name=definition.name,
            workflow_version=definition.version,
            status="FAILED",
            error=str(saga.get("error") or "Saga falhou; veja os resultados de compensação."),
            output=dict(state.get("nodes") or {}),
            state=state,
            trace=list(state.get("trace") or []),
        )

    async def arun(
        self,
        name: str,
        payload: dict[str, Any],
        *,
        version: int | None = None,
        execution_id: str | None = None,
        runtime_context: dict[str, Any] | None = None,
    ) -> WorkflowRunResult:
        definition = self.repository.get_version(name, version) if version else self.repository.get_active(name)
        eid = execution_id or str(uuid4())
        initial = {
            "execution_id": eid,
            "workflow_name": definition.name,
            "workflow_version": definition.version,
            "input": deepcopy(payload),
            "nodes": {},
            "vars": {},
            "output": {},
            "trace": [],
            "current_node": None,
            "runtime_context": deepcopy(runtime_context or {}),
        }
        if self._saga_enabled(definition):
            initial["saga"] = {
                "enabled": True,
                "status": "RUNNING",
                "completed_steps": [],
                "compensation_trace": [],
                "compensation_errors": [],
                "failed_step": None,
                "error": None,
                "current_step": None,
                "current_compensation": None,
            }
        config = {"configurable": {"thread_id": eid}}
        if self.allow_deterministic_fallback:
            try:
                import langgraph  # noqa: F401
            except ModuleNotFoundError:
                return await self._run_fallback(definition, initial, start_node=definition.start, execution_id=eid)
        phase = "compile"
        try:
            graph = self._compile(definition)
            phase = "ainvoke"
            logger.debug("workflow_langgraph_before_ainvoke diagnostics=%s", self._runtime_diagnostics(graph=graph, config=config, phase=phase))
            state = await graph.ainvoke(initial, config=config)
            phase = "aget_state"
            snapshot = await graph.aget_state(config)
            interrupts = self._snapshot_interrupts(snapshot)
            if interrupts:
                pause = interrupts[-1]
                return WorkflowRunResult(
                    execution_id=eid,
                    workflow_name=name,
                    workflow_version=definition.version,
                    status="PAUSED",
                    output=dict(state.get("nodes") or {}),
                    state=state,
                    pause=pause if isinstance(pause, dict) else {"value": pause},
                    trace=list(state.get("trace") or []),
                )
            if self._is_structurally_terminal(definition, state):
                return self._result_from_state(definition, eid, state)
            if getattr(snapshot, "next", None):
                raise RuntimeError(
                    "LangGraph retornou trabalho pendente sem interrupt real em estado não terminal; "
                    f"workflow={definition.name!r} current_node={state.get('current_node')!r} "
                    f"next={getattr(snapshot, 'next', None)!r}"
                )
            return self._result_from_state(definition, eid, state)
        except Exception as exc:
            # Preserve the last durable LangGraph snapshot instead of discarding
            # every node completed before the failure. This is critical for
            # transactional workflows: a protocol/tool may have succeeded before
            # a later external API failed, and callers need that evidence for
            # recovery, idempotency and customer messaging.
            partial = initial
            try:
                graph = locals().get("graph")
                if graph is not None:
                    snapshot = await graph.aget_state(config)
                    values = getattr(snapshot, "values", None)
                    if isinstance(values, dict) and values:
                        partial = values
            except Exception:
                partial = initial
            return WorkflowRunResult(
                execution_id=eid,
                workflow_name=name,
                workflow_version=definition.version,
                status="FAILED",
                error=str(exc),
                error_details=_exception_details(
                    exc,
                    runtime_context=self._runtime_diagnostics(
                        graph=locals().get("graph"), config=config, phase=locals().get("phase", "unknown")
                    ),
                ),
                output=dict(partial.get("nodes") or {}),
                state=partial,
                trace=list(partial.get("trace") or []),
            )

    async def aresume(
        self,
        name: str,
        execution_id: str,
        resume_value: Any,
        *,
        version: int | None = None,
    ) -> WorkflowRunResult:
        definition = self.repository.get_version(name, version) if version else self.repository.get_active(name)
        config = {"configurable": {"thread_id": execution_id}}
        if self.allow_deterministic_fallback:
            try:
                import langgraph  # noqa: F401
            except ModuleNotFoundError:
                return await self._resume_fallback(name, execution_id, resume_value, version=version)
        try:
            from langgraph.types import Command
        except ModuleNotFoundError as exc:
            raise ModuleNotFoundError("langgraph não está instalado") from exc
        phase = "compile"
        try:
            graph = self._compile(definition)
            phase = "ainvoke_resume"
            logger.debug("workflow_langgraph_before_resume diagnostics=%s", self._runtime_diagnostics(graph=graph, config=config, phase=phase))
            state = await graph.ainvoke(Command(resume=resume_value), config=config)
            phase = "aget_state_resume"
            snapshot = await graph.aget_state(config)
            # Some LangGraph/checkpointer combinations keep exposing a durable
            # interrupt from the previous pause after resume. Once execution has
            # advanced to a node whose active edge is END, terminal state is
            # authoritative and that interrupt is stale.
            if self._is_structurally_terminal(definition, state):
                return self._result_from_state(definition, execution_id, state)
            interrupts = self._snapshot_interrupts(snapshot)
            if interrupts:
                pause = interrupts[-1]
                return WorkflowRunResult(
                    execution_id=execution_id,
                    workflow_name=name,
                    workflow_version=definition.version,
                    status="PAUSED",
                    output=dict(state.get("nodes") or {}),
                    state=state,
                    pause=pause if isinstance(pause, dict) else {"value": pause},
                    trace=list(state.get("trace") or []),
                )
            if getattr(snapshot, "next", None):
                raise RuntimeError(
                    "LangGraph retornou trabalho pendente sem interrupt real em estado não terminal; "
                    f"workflow={definition.name!r} current_node={state.get('current_node')!r} "
                    f"next={getattr(snapshot, 'next', None)!r}"
                )
            return self._result_from_state(definition, execution_id, state)
        except Exception as exc:
            partial: dict[str, Any] = {}
            try:
                graph = locals().get("graph")
                if graph is not None:
                    snapshot = await graph.aget_state(config)
                    values = getattr(snapshot, "values", None)
                    if isinstance(values, dict):
                        partial = values
            except Exception:
                partial = {}
            return WorkflowRunResult(
                execution_id=execution_id,
                workflow_name=name,
                workflow_version=definition.version,
                status="FAILED",
                error=str(exc),
                error_details=_exception_details(
                    exc,
                    runtime_context=self._runtime_diagnostics(
                        graph=locals().get("graph"), config=config, phase=locals().get("phase", "unknown")
                    ),
                ),
                output=dict(partial.get("nodes") or {}),
                state=partial,
                trace=list(partial.get("trace") or []),
            )

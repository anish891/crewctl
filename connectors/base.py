import inspect
import time
import requests
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Type
from pydantic import create_model, BaseModel, Field
from crewai.tools import BaseTool
from security.guardrails import enforce_tool_guardrail, is_read_only_tool
from security.rbac import check_permission, normalize_role
from utils.logger import get_logger

logger = get_logger("connectors.base")


@dataclass
class ToolContext:
    """Who is calling a tool, in which run, and which policy applies."""
    agent_role: str = "unknown"
    run_id: Optional[str] = None
    config_dir: str = "."
    # Shared with the orchestrator, which updates "current_task" as tasks advance
    task_ref: Dict[str, str] = field(default_factory=dict)


def run_guarded(
    context: Optional[ToolContext],
    tool_name: str,
    args: Dict[str, Any],
    execute: Callable[[], Any],
    read_only: Optional[bool] = None,
) -> str:
    """
    The single path every agent tool call takes: RBAC, then human approval for
    anything that writes, then execution, with each outcome audited. A failure
    in either check denies the call.
    """
    context = context or ToolContext()
    started = time.monotonic()

    def audit(status: str, output: str) -> None:
        try:
            from monitoring.tracer import StepEvent, publish_step_event
            publish_step_event(StepEvent(
                run_id=context.run_id or "",
                timestamp=datetime.now(),
                agent_name=context.agent_role,
                task=context.task_ref.get("current_task", ""),
                tool_called=tool_name,
                tool_input=args,
                tool_output=output,
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.0,
                latency_ms=int((time.monotonic() - started) * 1000),
                status=status,
            ))
        except Exception as e:
            logger.error(f"Audit log write failed: {e}")

    try:
        check_permission(normalize_role(context.agent_role), tool_name, context.config_dir)
        enforce_tool_guardrail(context.agent_role, tool_name, args, read_only=read_only)
    except PermissionError as e:
        message = f"Permission Denied: {e}"
        audit("denied", message)
        return message
    except Exception as e:
        logger.error(f"Security check failed for '{tool_name}': {e}")
        message = "Permission Denied: the security check could not be completed."
        audit("denied", message)
        return message

    try:
        result = str(execute())
    except Exception as e:
        message = f"Error executing {tool_name}: {e}"
        audit("error", message)
        return message
    audit("tool_call", result)
    return result


def _is_temporary(error: Exception) -> bool:
    """Whether trying again could help. A refused or invalid request stays refused."""
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return error.response.status_code == 429 or error.response.status_code >= 500
    return isinstance(error, (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError))


class BaseConnector:
    """
    Base class for all enterprise connectors.
    Handles auth, retries, and wrapping methods as CrewAI tools.

    Methods named get_*, read_*, list_*, search* or scrape_* count as read-only.
    All other public methods need human approval and are never retried.
    """

    def __init__(self, name: str, config: Dict[str, Any] = None):
        self.name = name
        self.config = config or {}

    def authenticate(self) -> None:
        """Override in subclasses to set up credentials/sessions."""
        pass

    def retry(self, fn: Callable[..., Any], *args: Any, max_retries: int = 3, **kwargs: Any) -> Any:
        """Repeats fn after temporary network failures. Use max_retries=1 for writes."""
        delay = 1.0
        for attempt in range(max_retries):
            try:
                return fn(*args, **kwargs)
            except Exception as e:
                logger.warning(
                    f"Connector {self.name} attempt {attempt + 1}/{max_retries} failed: {e}"
                )
                if attempt == max_retries - 1 or not _is_temporary(e):
                    raise
                time.sleep(delay)
                delay *= 2.0

    def as_crewai_tools(self) -> List[BaseTool]:
        """
        Reflects on all public methods of the subclass and returns each one
        wrapped as a CrewAI BaseTool.
        """
        tools = []
        base_methods = set(dir(BaseConnector))

        for attr_name in dir(self):
            if attr_name.startswith("_") or attr_name in base_methods:
                continue
            member = getattr(self, attr_name)
            if not inspect.ismethod(member):
                continue
            tools.append(_make_tool(self, attr_name, member))

        return tools


class GuardedTool(BaseTool):
    """Base for all agent tools. The orchestrator sets context after creation."""
    context: Any = Field(default=None, exclude=True)


def _make_tool(connector: BaseConnector, method_name: str, method: Callable) -> BaseTool:
    """Creates a concrete tool class for a single connector method."""
    # Build the argument schema from the method signature
    fields: Dict[str, Any] = {}
    for param_name, param in inspect.signature(method).parameters.items():
        ann = param.annotation if param.annotation != inspect.Parameter.empty else Any
        if param.default is inspect.Parameter.empty:
            fields[param_name] = (ann, ...)
        elif param.default is None:
            fields[param_name] = (Optional[ann], None)
        else:
            fields[param_name] = (ann, param.default)

    schema_cls: Type[BaseModel] = create_model(
        f"{connector.name}_{method_name}_schema", **fields
    )
    tool_name = f"{connector.name}.{method_name}"
    tool_desc = (method.__doc__ or f"Execute {tool_name}.").strip()
    read_only = is_read_only_tool(tool_name)

    class _ConnectorTool(GuardedTool):
        name: str = tool_name          # type: ignore[assignment]
        description: str = tool_desc  # type: ignore[assignment]
        args_schema: Type[BaseModel] = schema_cls  # type: ignore[assignment]

        def _run(self, **kwargs: Any) -> str:  # type: ignore[override]
            def execute() -> Any:
                connector.authenticate()
                # A failed write may still have taken effect, so do not repeat it
                return connector.retry(method, max_retries=3 if read_only else 1, **kwargs)

            return run_guarded(self.context, tool_name, kwargs, execute, read_only)

    # Unique names keep Pydantic's and CrewAI's class registries free of clashes
    _ConnectorTool.__name__ = f"Tool_{connector.name}_{method_name}"
    _ConnectorTool.__qualname__ = f"Tool_{connector.name}_{method_name}"

    return _ConnectorTool()

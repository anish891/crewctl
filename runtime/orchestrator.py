import os
import yaml
import re
import time
from uuid import uuid4
from datetime import datetime
from typing import Any, Dict, List, Tuple, Optional
from concurrent.futures import ThreadPoolExecutor

from crewai import Agent, Task, Crew, Process
from runtime.llm_router import get_llm
from runtime.task_graph import resolve_execution_batches
from memory.knowledge import KnowledgeMemory, KNOWLEDGE_COLLECTION_ID
from monitoring.tracer import StepEvent, publish_step_event
from dataclasses import dataclass, field
from security.guardrails import validate_and_sanitize_input, sanitize_output, wrap_untrusted
from security.secrets import configure_backend
from utils.cost import count_tokens, calculate_step_cost
from utils.config import load_settings
from utils.logger import get_logger

# Import Connectors mapping
from connectors.base import ToolContext
from connectors.jira import JiraConnector
from connectors.servicenow import ServiceNowConnector
from connectors.sap import SapConnector
from connectors.sharepoint import SharePointConnector
from connectors.outlook import OutlookConnector
from connectors.confluence import ConfluenceConnector
from connectors.rest_auto import RESTAutoConnector
from connectors.web_search import WebSearchConnector
from connectors.local_file import LocalFileConnector

logger = get_logger("runtime.orchestrator")

CONNECTOR_MAP: Dict[str, Any] = {
    "jira": JiraConnector,
    "servicenow": ServiceNowConnector,
    "sap": SapConnector,
    "sharepoint": SharePointConnector,
    "outlook": OutlookConnector,
    "confluence": ConfluenceConnector,
    "web_search": WebSearchConnector,
    "local_file": LocalFileConnector,
}

@dataclass
class RunResult:
    run_id: str
    crew_name: str
    final_output: str
    steps: List[StepEvent] = field(default_factory=list)
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    elapsed_seconds: float = 0.0
    status: str = "completed"  # completed | failed | stopped

def resolve_agent_tools(tool_names: List[str], context: ToolContext) -> List[Any]:
    """
    Translates string representations of tools in agents.yaml into live CrewAI BaseTool configurations.
    The context tells each tool whose permissions apply and which run it belongs to.
    """
    config_dir = context.config_dir
    resolved_tools = []
    connectors_cache: Dict[str, Any] = {}
    settings = load_settings(config_dir)
    
    knowledge_memory = None

    for tool_str in tool_names:
        if tool_str == "knowledge.search":
            if not knowledge_memory:
                knowledge_memory = KnowledgeMemory(crew_id=KNOWLEDGE_COLLECTION_ID, config_dir=config_dir)
            resolved_tools.append(knowledge_memory.as_crewai_tool())
            continue

        parts = tool_str.split(".", 1)
        if len(parts) == 2:
            conn_name, method_name = parts
            if conn_name in CONNECTOR_MAP:
                if conn_name not in connectors_cache:
                    conn_class = CONNECTOR_MAP[conn_name]
                    # Attempt to extract connector settings
                    conn_config = {}
                    for src in settings.memory.knowledge.sources:
                        if src.get("type") == conn_name:
                            conn_config = src
                            break
                    connectors_cache[conn_name] = conn_class(name=conn_name, config=conn_config)
                
                connector = connectors_cache[conn_name]
                all_tools = connector.as_crewai_tools()
                matched = False
                for tool in all_tools:
                    if tool.name == tool_str:
                        resolved_tools.append(tool)
                        matched = True
                        break
                if not matched:
                    logger.warning(f"Method '{method_name}' was not found on connector '{conn_name}'")
            else:
                logger.warning(f"Unknown connector key '{conn_name}' in tool declaration '{tool_str}'")
        else:
            # Check if matching openapi auto-rest endpoints
            resolved_any = False
            for src in settings.memory.knowledge.sources:
                if src.get("type") in ["openapi", "rest"]:
                    spec_path = src.get("spec_url") or src.get("spec_path")
                    if spec_path:
                        conn_name = src.get("name", "openapi")
                        if conn_name not in connectors_cache:
                            connectors_cache[conn_name] = RESTAutoConnector(name=conn_name, config=src, spec_url_or_path=spec_path)
                        rest_tools = connectors_cache[conn_name].from_openapi()
                        for rt in rest_tools:
                            if rt.name.lower() == tool_str.lower():
                                resolved_tools.append(rt)
                                resolved_any = True
                                break
                if resolved_any:
                    break
            if not resolved_any:
                logger.warning(f"Could not map tool name '{tool_str}' to any active connector.")
                
    for tool in resolved_tools:
        tool.context = context
    return resolved_tools

def fill_task_outputs(description: str, task_outputs: Dict[str, str]) -> str:
    """
    Replaces {task_name} with that task's output, marked as untrusted data.
    Any other braces, such as JSON examples, are left alone.
    """
    def replace(match: "re.Match") -> str:
        key = match.group(1)
        if key not in task_outputs:
            return match.group(0)
        return wrap_untrusted(task_outputs[key], f"output of task '{key}'")

    return re.sub(r"\{([\w-]+)\}", replace, description)

class CrewOrchestrator:
    """
    Enterprise No-Code Crew Orchestration engine.
    Imports configurations from yaml manifests, sets up connectors, RBAC filters,
    handles retries and outputs RunResults.
    """
    def __init__(self, config_dir: str = "."):
        self.config_dir = config_dir
        self.settings = load_settings(config_dir)
        configure_backend(self.settings.secrets_backend)
        self.run_id = str(uuid4())
        self.crew_name = os.path.basename(os.path.abspath(config_dir)) or "No-Code Agent Crew"
        self.captured_steps: List[StepEvent] = []

    def _build_callbacks(self, task_ref: Dict[str, str]) -> Tuple[Any, Any]:
        """
        Returns the (step, task) callbacks that record an agent's thoughts and
        each task's result. Tool calls are recorded by the tools themselves
        (connectors.base.run_guarded). CrewAI calls the step callback for tool
        steps or final answers depending on the model, so results are taken from
        the task callback, which always runs exactly once per task.
        """
        last_step = {"time": time.monotonic()}

        def record(text: str, read: str, status: str) -> None:
            now = time.monotonic()
            latency_ms = int((now - last_step["time"]) * 1000)
            last_step["time"] = now

            tokens_in = count_tokens(read)
            tokens_out = count_tokens(text)
            event = StepEvent(
                run_id=self.run_id,
                timestamp=datetime.now(),
                agent_name=task_ref.get("agent_role", "unknown"),
                task=task_ref.get("current_task", "unknown"),
                tool_called="None",
                tool_input={},
                tool_output=text,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=calculate_step_cost(tokens_in, tokens_out, self.settings.default_llm),
                latency_ms=latency_ms,
                status=status,
            )
            self.captured_steps.append(event)
            publish_step_event(event)

        def on_step(step: Any) -> None:
            if hasattr(step, "tool"):
                record(str(getattr(step, "thought", "") or ""), str(getattr(step, "tool_input", "")), "thinking")

        def on_task_done(output: Any) -> None:
            record(str(output.raw), str(output.description), "done")

        return on_step, on_task_done

    def _publish_lifecycle(self, task: str, output: str, status: str, latency_ms: int = 0) -> None:
        publish_step_event(StepEvent(
            run_id=self.run_id,
            timestamp=datetime.now(),
            agent_name="Orchestrator",
            task=task,
            tool_called="None",
            tool_input={},
            tool_output=output,
            tokens_in=sum(e.tokens_in for e in self.captured_steps),
            tokens_out=sum(e.tokens_out for e in self.captured_steps),
            cost_usd=sum(e.cost_usd for e in self.captured_steps),
            latency_ms=latency_ms,
            status=status,
        ), crew_name=self.crew_name)

    def run_crew(self) -> RunResult:
        """
        Runs the crew. Every run that starts is also recorded as finished,
        including runs that fail while loading their configuration.
        """
        start_time = time.monotonic()
        self._publish_lifecycle(
            "Orchestration Initializing",
            f"Starting Run {self.run_id} on crew '{self.crew_name}'",
            "thinking",
        )

        status = "failed"
        output = "Execution stopped before it finished."
        try:
            output = self._execute()
            status = "completed"
        except Exception as e:
            logger.error(f"Execution crashed during Crew execution: {e}")
            output = f"Execution Failure: {e}"
        finally:
            # Also reached on Ctrl-C, so the run is not left as "running"
            output = sanitize_output(output)
            elapsed = time.monotonic() - start_time
            self._publish_lifecycle("Orchestration Finished", output, status, int(elapsed * 1000))

        return RunResult(
            run_id=self.run_id,
            crew_name=self.crew_name,
            final_output=output,
            steps=self.captured_steps,
            total_tokens=sum(e.tokens_in + e.tokens_out for e in self.captured_steps),
            total_cost_usd=sum(e.cost_usd for e in self.captured_steps),
            elapsed_seconds=elapsed,
            status=status,
        )

    def _load_yaml(self, filename: str) -> Dict[str, Any]:
        path = os.path.join(self.config_dir, filename)
        if not os.path.exists(path):
            raise FileNotFoundError(f"{filename} not found in directory: {self.config_dir}")
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if not isinstance(data, dict):
            raise ValueError(f"{filename} must contain a mapping of names to settings")
        return data

    def _make_agent(self, info: Dict[str, Any], task_ref: Dict[str, str]) -> Agent:
        role = info.get("role", "Assistant")
        context = ToolContext(
            agent_role=role, run_id=self.run_id, config_dir=self.config_dir, task_ref=task_ref
        )
        return Agent(
            role=role,
            goal=info.get("goal", "Support operations"),
            backstory=info.get("backstory", ""),
            llm=get_llm(info.get("llm") or self.settings.default_llm),
            tools=resolve_agent_tools(info.get("tools") or [], context),
            max_iter=self.settings.max_steps_default,
            verbose=True,
            allow_delegation=False,
        )

    def _execute(self) -> str:
        """Builds agents and tasks from YAML, runs them and returns the final output."""
        agents_data = self._load_yaml("agents.yaml")
        tasks_data = self._load_yaml("tasks.yaml")

        descriptions: Dict[str, str] = {}
        for task_key, info in tasks_data.items():
            if info.get("agent") not in agents_data:
                raise ValueError(f"Agent '{info.get('agent')}' declared in task '{task_key}' does not exist.")
            # Only the operator's own text is checked here. Earlier outputs are
            # inserted later and marked as untrusted, so they cannot abort a run.
            is_safe, description, warning = validate_and_sanitize_input(info.get("description", ""))
            if not is_safe:
                raise ValueError(f"Task '{task_key}' blocked by Input Guardrail: {warning}")
            descriptions[task_key] = description

        if self.settings.process.lower() == "parallel":
            return self._run_parallel(agents_data, tasks_data, descriptions)
        return self._run_in_order(agents_data, tasks_data, descriptions)

    def _run_parallel(self, agents_data: Dict[str, Any], tasks_data: Dict[str, Any], descriptions: Dict[str, str]) -> str:
        task_outputs: Dict[str, str] = {}

        def run_single_task(task_key: str) -> Tuple[str, str]:
            info = tasks_data[task_key]
            agent_info = agents_data[info["agent"]]
            task_ref = {"current_task": task_key, "agent_role": agent_info.get("role", "Assistant")}
            # CrewAI 1.15+ raises "Executor is already running" if the same Agent
            # is used in two concurrent kickoffs, so every task gets a fresh one.
            agent = self._make_agent(agent_info, task_ref)
            task = Task(
                description=fill_task_outputs(descriptions[task_key], task_outputs),
                expected_output=info.get("expected_output", "Success"),
                agent=agent,
            )
            logger.info(f"Kicking off parallel Task: {task_key}")
            on_step, on_task_done = self._build_callbacks(task_ref)
            result = Crew(
                agents=[agent],
                tasks=[task],
                step_callback=on_step,
                task_callback=on_task_done,
                verbose=True,
            ).kickoff()
            return task_key, getattr(result, "raw", str(result))

        for batch in resolve_execution_batches(tasks_data):
            if len(batch) == 1:
                results = [run_single_task(batch[0])]
            else:
                with ThreadPoolExecutor(max_workers=len(batch)) as executor:
                    results = list(executor.map(run_single_task, batch))
            task_outputs.update(results)

        return list(task_outputs.values())[-1] if task_outputs else "No tasks executed."

    def _run_in_order(self, agents_data: Dict[str, Any], tasks_data: Dict[str, Any], descriptions: Dict[str, str]) -> str:
        """Sequential and hierarchical modes: one crew runs the tasks as listed."""
        task_ref: Dict[str, str] = {}
        remaining = list(tasks_data)

        def start_next_task() -> None:
            if remaining:
                task_key = remaining.pop(0)
                agent_info = agents_data[tasks_data[task_key]["agent"]]
                task_ref.update(current_task=task_key, agent_role=agent_info.get("role", "Assistant"))

        on_step, on_task_done = self._build_callbacks(task_ref)

        def finish_task(output: Any) -> None:
            on_task_done(output)
            start_next_task()

        start_next_task()
        agents = {key: self._make_agent(info, task_ref) for key, info in agents_data.items()}
        tasks = [
            Task(
                description=descriptions[task_key],
                expected_output=info.get("expected_output", "Output description"),
                agent=agents[info["agent"]],
            )
            for task_key, info in tasks_data.items()
        ]

        hierarchical = self.settings.process.lower() == "hierarchical"
        crew = Crew(
            agents=list(agents.values()),
            tasks=tasks,
            process=Process.hierarchical if hierarchical else Process.sequential,
            step_callback=on_step,
            task_callback=finish_task,
            verbose=True,
            **({"manager_llm": get_llm(self.settings.default_llm)} if hierarchical else {}),
        )
        logger.info(f"Kicking off sequential/hierarchical Crew: '{self.crew_name}'")
        result = crew.kickoff()
        return getattr(result, "raw", str(result))

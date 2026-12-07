import json
from typing import Any, Callable

from openai import OpenAI

from agents.context_agent import run_context_agent
from agents.tool_agent import TOOL_REGISTRY, tool_agent
from context.windows import (
    get_app_aliases,
    list_windows,
    list_windows_atspi,
    list_windows_gdbus,
)

CONTEXT_FUNCTIONS: dict[str, Callable[[], Any]] = {
    "list_windows": list_windows,
    "get_app_aliases": get_app_aliases,
    "list_windows_atspi": list_windows_atspi,
    "list_windows_gdbus": list_windows_gdbus,
}


def _parse_json_response(raw: str) -> dict[str, Any]:
    """Parse a JSON object from an LLM response, stripping optional code fences."""
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        # Drop opening ```json / ``` and closing ```
        inner = lines[1:-1] if lines[-1].strip() == "```" else lines[1:]
        text = "\n".join(inner).strip()
    return json.loads(text)


def _format_context(raw_ctx: Any) -> str:
    """Format fetched context (e.g. list of Window objects) into a readable string."""
    if isinstance(raw_ctx, list):
        formatted_items = []
        for item in raw_ctx:
            if hasattr(item, "window_id") and hasattr(item, "name"):
                formatted_items.append(f"{item.window_id} {item.name}")
            else:
                formatted_items.append(str(item))
        return "\n".join(formatted_items)
    return str(raw_ctx)


class AgentState:
    def __init__(self):
        self.messages: list[dict[str, Any]] = []
        self.plan: dict[str, Any] = {}
        self.tool: str | None = None
        self.arguments: dict[str, Any] | list[Any] = {}
        self.result: Any = None


class Workflow:
    def __init__(self, model: str = "Qwen2.5-1.5B-Instruct"):
        self.state = AgentState()
        self.model = model
        self.client = OpenAI(
            base_url="http://127.0.0.1:8080/v1",
            api_key="Not-needed",
        )

        self.orchestrator_system_instruction = (
            "You are an orchestrator for a desktop assistant. "
            "Given a user query, respond ONLY with a valid JSON object containing:\n"
            '- "tool_category": "screen" or "system"\n'
            '- "tool_resolution_instruction": concise instruction to select the right tool\n'
            '- "context_resolution_instruction": instruction for resolving arguments from context, or null if not needed\n'
            '- "context_function": one of ["list_windows", "get_app_aliases", "list_windows_atspi", "list_windows_gdbus"] or null if not needed'
        )

    def orchestrator(self, query: str) -> dict[str, Any]:
        """Classify the query and produce a structured execution plan."""
        self.state.messages.append({"role": "user", "content": query})
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": self.orchestrator_system_instruction},
                {"role": "user", "content": query},
            ],
        )
        content = response.choices[0].message.content or "{}"
        self.state.messages.append({"role": "assistant", "content": content})
        self.state.plan = _parse_json_response(content)
        return self.state.plan

    def tool_resolution(self) -> str | None:
        """Resolve the target tool function using the orchestrator's plan."""
        category = self.state.plan.get("tool_category")
        instruction = self.state.plan.get("tool_resolution_instruction", "")
        raw_result = tool_agent(category, instruction)

        # Support dict/object/JSON-string responses from cactus.Cactus.complete
        if isinstance(raw_result, str):
            try:
                parsed = _parse_json_response(raw_result)
                self.state.tool = parsed.get("name") or parsed.get("tool")
                self.state.arguments = parsed.get("arguments", {})
            except json.JSONDecodeError:
                self.state.tool = raw_result.strip()
        elif isinstance(raw_result, dict):
            self.state.tool = raw_result.get("name") or raw_result.get("tool")
            self.state.arguments = raw_result.get("arguments", {})
        elif hasattr(raw_result, "name"):
            self.state.tool = raw_result.name
            self.state.arguments = getattr(raw_result, "arguments", {})

        return self.state.tool

    def context_resolution(self) -> dict[str, Any] | list[Any]:
        """Fetch runtime context and resolve tool arguments if required by the plan."""
        ctx_fn_name = self.state.plan.get("context_function")
        ctx_instruction = self.state.plan.get("context_resolution_instruction")
        if not ctx_fn_name or not ctx_instruction:
            return self.state.arguments

        ctx_fn = CONTEXT_FUNCTIONS.get(ctx_fn_name)
        if ctx_fn is None:
            raise ValueError(f"Unknown context function: {ctx_fn_name}")

        formatted_ctx = _format_context(ctx_fn())
        prompt = (
            f"Tool: {self.state.tool}. {ctx_instruction} "
            "Return ONLY a JSON object or array of the resolved arguments."
        )
        raw_args = run_context_agent(formatted_ctx, prompt) or "{}"
        try:
            self.state.arguments = _parse_json_response(raw_args)
        except json.JSONDecodeError:
            self.state.arguments = [raw_args.strip()]

        return self.state.arguments

    def execute(self) -> Any:
        """Execute the resolved tool function with its arguments and update state."""
        if not self.state.tool or self.state.tool not in TOOL_REGISTRY:
            raise ValueError(f"Unknown or unresolved tool: {self.state.tool}")

        fn = TOOL_REGISTRY[self.state.tool]
        args = self.state.arguments
        if isinstance(args, dict):
            self.state.result = fn(**args)
        elif isinstance(args, list):
            self.state.result = fn(*args)
        else:
            self.state.result = fn(args)

        return self.state.result

    def run(self, query: str) -> AgentState:
        """Run the full sequential workflow for a user query."""
        self.orchestrator(query)
        self.tool_resolution()
        self.context_resolution()
        self.execute()
        return self.state

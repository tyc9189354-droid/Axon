"""Shared state contract for the future LangGraph supervisor.

Only concise messages and workspace-relative artifact references belong here.
Path resolution, action authorization and actual graph execution are separate.
"""

from typing import Annotated, Any, TypedDict

from app.protocol import ArtifactReference

MAX_ITERATIONS = 10
MAX_LOCAL_RETRIES = 2
MAX_ERROR_CONTEXT = 2000


def add_messages(left: list[Any], right: list[Any]) -> list[Any]:
    """Delegate to LangGraph's reducer only when the graph is used."""
    from langgraph.graph.message import add_messages as langgraph_add_messages

    return langgraph_add_messages(left, right)


class AgentState(TypedDict):
    thread_id: str
    active_skills: list[str]
    messages: Annotated[list[Any], add_messages]
    task_plan: list[dict[str, Any]]
    current_agent: str
    artifacts: list[ArtifactReference]
    iteration_count: int
    coder_retry_count: int
    error_context: str
    pending_action: dict[str, Any] | None


def create_agent_state(
    thread_id: str, *, active_skills: list[str] | None = None
) -> AgentState:
    """Initialize independent state for a thread; no implicit skill activation."""
    return {
        "thread_id": thread_id,
        "active_skills": list(active_skills) if active_skills is not None else [],
        "messages": [],
        "task_plan": [],
        "current_agent": "supervisor",
        "artifacts": [],
        "iteration_count": 0,
        "coder_retry_count": 0,
        "error_context": "",
        "pending_action": None,
    }


def truncate_error_context(stderr: str) -> str:
    """Keep only the last 2,000 characters of a subprocess error."""
    return stderr[-MAX_ERROR_CONTEXT:]


class GraphAgentState(AgentState):
    """Internal Phase 2 fields; the v1.6 wire contract remains unchanged."""

    attachments: list[str]
    mode: str
    prompt: str
    status: str
    route: str
    current_task: str
    observations: list[dict[str, str]]
    final_answer: str

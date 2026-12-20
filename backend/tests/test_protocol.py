from importlib.util import find_spec
import json
from pathlib import Path
from typing import get_type_hints
import unittest

from pydantic import ValidationError

from app.agents.state import (
    AgentState,
    MAX_ERROR_CONTEXT,
    MAX_ITERATIONS,
    MAX_LOCAL_RETRIES,
    add_messages,
    create_agent_state,
    truncate_error_context,
)
from app.protocol import CLIENT_MESSAGE_ADAPTER, ServerEvent


FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "protocol.json").read_text(encoding="utf-8")
)


class ProtocolTests(unittest.TestCase):
    def test_client_examples_round_trip(self) -> None:
        for message in FIXTURES["client_messages"]:
            with self.subTest(action=message["action"]):
                parsed = CLIENT_MESSAGE_ADAPTER.validate_json(json.dumps(message))
                self.assertEqual(parsed.model_dump(mode="json", exclude_none=True), message)

    def test_all_run_modes(self) -> None:
        for mode in ("hybrid", "gemini_only", "local_only"):
            parsed = CLIENT_MESSAGE_ADAPTER.validate_python(
                {**FIXTURES["client_messages"][0], "mode": mode}
            )
            self.assertEqual(parsed.mode, mode)

    def test_invalid_client_contracts(self) -> None:
        run, hitl, cancel = FIXTURES["client_messages"]
        for message in (
            {**run, "action": "unknown"},
            {**run, "mode": "remote"},
            {**run, "unexpected": "field"},
            {**run, "thread_id": "not-a-uuid"},
            {**run, "prompt": 12},
            {**hitl, "decision": "yes"},
            {**cancel, "attachments": []},
            {k: v for k, v in run.items() if k != "active_skills"},
        ):
            with self.subTest(message=message), self.assertRaises(ValidationError):
                CLIENT_MESSAGE_ADAPTER.validate_json(json.dumps(message))

    def test_event_round_trip_and_all_types(self) -> None:
        event = FIXTURES["server_event"]
        self.assertEqual(ServerEvent.model_validate(event).model_dump(mode="json"), event)
        for event_type in (
            "node_start", "token_stream", "model_switched", "usage_update",
            "artifact_created", "hitl_required", "error", "cancelled", "done",
        ):
            with self.subTest(event_type=event_type):
                self.assertEqual(
                    ServerEvent.model_validate({**event, "event_type": event_type}).event_type,
                    event_type,
                )

    def test_invalid_event_contracts(self) -> None:
        event = FIXTURES["server_event"]
        for candidate in (
            {**event, "event_type": "running"},
            {**event, "seq_id": 0},
            {**event, "seq_id": "1"},
            {**event, "timestamp": "2026-12-20T10:00:00"},
            {**event, "timestamp": 1760000000},
            {**event, "timestamp": "1760000000"},
            {**event, "payload": []},
        ):
            with self.subTest(event=candidate), self.assertRaises(ValidationError):
                ServerEvent.model_validate(candidate)


class AgentStateTests(unittest.TestCase):
    def test_state_fields_and_defaults(self) -> None:
        initial = create_agent_state("550e8400-e29b-41d4-a716-446655440000")
        self.assertEqual(set(initial), set(AgentState.__required_keys__))
        self.assertEqual(initial["active_skills"], [])
        self.assertEqual(initial["current_agent"], "supervisor")
        self.assertEqual(initial["iteration_count"], 0)
        self.assertEqual(initial["coder_retry_count"], 0)
        self.assertEqual(initial["artifacts"], [])
        self.assertIsNone(initial["pending_action"])
        self.assertEqual(MAX_ITERATIONS, 10)
        self.assertEqual(MAX_LOCAL_RETRIES, 2)
        reducer = get_type_hints(AgentState, include_extras=True)["messages"].__metadata__[0]
        self.assertIs(reducer, add_messages)

    def test_instances_do_not_share_mutable_defaults(self) -> None:
        explicit = ["media"]
        first = create_agent_state("first", active_skills=explicit)
        second = create_agent_state("second")
        first["active_skills"].append("other")
        first["messages"].append({"content": "brief"})
        self.assertEqual(explicit, ["media"])
        self.assertEqual(second["active_skills"], [])
        self.assertEqual(second["messages"], [])

    @unittest.skipUnless(find_spec("langgraph"), "LangGraph dependency is not installed")
    def test_real_langgraph_state_and_message_reducer(self) -> None:
        from langgraph.graph import StateGraph

        graph = StateGraph(AgentState)
        self.assertEqual(set(graph.channels), set(AgentState.__required_keys__))
        messages = add_messages(
            [{"role": "user", "content": "before", "id": "message-1"}],
            [{"role": "user", "content": "after", "id": "message-1"}],
        )
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].content, "after")

    def test_error_context_is_bounded(self) -> None:
        stderr = "a" * MAX_ERROR_CONTEXT + "tail"
        self.assertEqual(len(truncate_error_context(stderr)), MAX_ERROR_CONTEXT)
        self.assertTrue(truncate_error_context(stderr).endswith("tail"))

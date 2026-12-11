"""Weave tracing is optional: a pass-through without a key or without weave,
and one named trace per agent role when both are present."""
import contextlib
import importlib.machinery
import os
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-for-unit-tests")

from codeagent_mcp import tracing
from codeagent_mcp.base import BaseAgent
from codeagent_mcp.specialized import CoderAgent, DebuggerAgent, ExplainerAgent, ReviewerAgent


def _mock_reply(text: str) -> MagicMock:
    block = MagicMock()
    block.type = "text"
    block.text = text
    response = MagicMock()
    response.content = [block]
    response.stop_reason = "end_turn"
    return response


@pytest.fixture
def anthropic_client():
    with patch("codeagent_mcp.base.anthropic.Anthropic") as client_cls:
        client = client_cls.return_value
        client.beta.messages.create.return_value = _mock_reply("print('hi')")
        client.messages.create.return_value = _mock_reply("print('hi')")
        yield client


@pytest.fixture
def fake_weave(monkeypatch):
    """A stand-in weave module that records what tracing asks of it."""
    module = types.ModuleType("weave")
    module.__spec__ = importlib.machinery.ModuleSpec("weave", None)
    module.init = MagicMock()
    module.op_names = []
    module.seen_inputs = []
    module.seen_attributes = []

    def op(fn, name, postprocess_inputs):
        module.op_names.append(name)

        def traced(*args, **kwargs):
            module.seen_inputs.append(postprocess_inputs({"self": args[0], "user_query": args[1]}))
            return fn(*args, **kwargs)
        return traced

    @contextlib.contextmanager
    def attributes(attrs):
        module.seen_attributes.append(attrs)
        yield

    module.op = op
    module.attributes = attributes
    monkeypatch.setitem(sys.modules, "weave", module)
    return module


class TestTracingOff:
    def test_disabled_without_key(self, fake_weave):
        assert not tracing.tracing_enabled()
        assert tracing.get_weave() is None

    def test_disabled_without_weave_installed(self, monkeypatch):
        monkeypatch.setenv("WANDB_API_KEY", "dummy")
        monkeypatch.setitem(sys.modules, "weave", None)  # import weave -> ImportError
        assert not tracing.tracing_enabled()
        assert tracing.get_weave() is None

    def test_no_key_is_a_pass_through(self, fake_weave, anthropic_client):
        assert CoderAgent().generate_response("write hello") == "print('hi')"
        fake_weave.init.assert_not_called()
        assert fake_weave.op_names == []

    def test_decorator_keeps_the_method_name(self):
        assert BaseAgent.generate_response.__name__ == "generate_response"


class TestTracingOn:
    @pytest.fixture(autouse=True)
    def key(self, monkeypatch):
        monkeypatch.setenv("WANDB_API_KEY", "dummy")

    def test_inits_the_codeagent_project_once(self, fake_weave, anthropic_client):
        agent = CoderAgent()
        agent.generate_response("a")
        agent.generate_response("b")
        fake_weave.init.assert_called_once_with("codeagent")

    def test_one_op_per_role_with_role_in_name(self, fake_weave, anthropic_client):
        for cls in (CoderAgent, ReviewerAgent, DebuggerAgent, ExplainerAgent):
            cls().generate_response("x")
        CoderAgent().generate_response("again")  # reuses the Coder's op
        assert fake_weave.op_names == [
            "CoderAgent.developer",
            "ReviewerAgent.code_reviewer",
            "DebuggerAgent.bug_hunter",
            "ExplainerAgent.code_explainer",
        ]

    def test_logs_prompt_but_not_the_agent_object(self, fake_weave, anthropic_client):
        CoderAgent().generate_response("write hello")
        assert fake_weave.seen_inputs == [{"user_query": "write hello"}]

    def test_attributes_carry_role_and_model(self, fake_weave, anthropic_client, monkeypatch):
        monkeypatch.setenv("CODER_MODEL", "claude-opus-5-5")
        CoderAgent().generate_response("x")
        assert fake_weave.seen_attributes == [
            {"agent": "CoderAgent", "role": "Developer", "model": "claude-opus-5-5"}
        ]

    def test_traced_call_returns_the_same_result(self, fake_weave, anthropic_client):
        assert CoderAgent().generate_response("x") == "print('hi')"

    def test_init_failure_falls_back_to_untraced(self, fake_weave, anthropic_client):
        fake_weave.init.side_effect = RuntimeError("no network")
        assert CoderAgent().generate_response("x") == "print('hi')"
        assert fake_weave.op_names == []
        CoderAgent().generate_response("y")
        fake_weave.init.assert_called_once()  # not retried on every call

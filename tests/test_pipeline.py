"""run_pipeline: structured results, and the same loop as run_full_pipeline."""
import json
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-for-unit-tests")

from codeagent_mcp import pipeline, plugin_server
from codeagent_mcp.pipeline import run_pipeline
from codeagent_mcp.specialized import DebugResult, Dispute, Review, TestResult

PASS = Review(True, [])
FAIL = Review(False, ["off by one"])
TESTS_PASS = TestResult(passed=True)
TESTS_FAIL = TestResult(passed=False, output="1 failed")


def _mocks(reviews, test_results=(), code="x = 1", fixes=None):
    """Mocked agents with scripted outputs. Each debug round returns fixed_N."""
    coder, reviewer, tester, debugger, explainer = (MagicMock() for _ in range(5))
    coder.generate_response.return_value = code
    reviewer.review.side_effect = list(reviews)
    tester.write_tests.return_value = "def test_x(): pass"
    debugger.fix.side_effect = fixes or [f"x = {n}" for n in range(2, 10)]
    explainer.explain.return_value = "Sets x."
    agents = dict(coder=coder, reviewer=reviewer, tester=tester, debugger=debugger, explainer=explainer)
    classes = dict(
        CoderAgent=MagicMock(return_value=coder),
        ReviewerAgent=MagicMock(return_value=reviewer),
        TesterAgent=MagicMock(return_value=tester),
        DebuggerAgent=MagicMock(return_value=debugger),
        ExplainerAgent=MagicMock(return_value=explainer),
        run_tests=MagicMock(side_effect=list(test_results)),
    )
    return classes, agents


def _run(reviews, test_results=(), **kwargs):
    classes, agents = _mocks(reviews, test_results)
    with patch.multiple(pipeline, **classes):
        return run_pipeline("set x", **kwargs), agents


class TestRunPipeline:
    def test_pass_first_try(self):
        result, agents = _run([PASS], [TESTS_PASS])
        assert result.passed and result.reviewer_passed and result.first_review_passed
        assert result.attempts == 1
        assert result.debug_rounds == 0
        assert result.final_code == "x = 1"
        agents["debugger"].fix.assert_not_called()

    def test_review_fail_then_pass(self):
        result, agents = _run([FAIL, PASS], [TESTS_PASS])
        assert result.passed
        assert not result.first_review_passed
        assert result.attempts == 2
        assert result.debug_rounds == 1
        assert result.final_code == "x = 2"
        assert result.review_verdicts == [False, True]
        # the debugger got the review text and the original prompt
        agents["debugger"].fix.assert_called_once_with("x = 1", FAIL.as_text(), "set x")

    def test_failed_tests_go_to_the_debugger(self):
        result, agents = _run([PASS, PASS], [TESTS_FAIL, TESTS_PASS])
        assert result.passed
        assert result.first_review_passed  # reviewer said PASS; the tests caught it
        assert result.debug_rounds == 1
        agents["debugger"].fix.assert_called_once_with("x = 1", TESTS_FAIL.as_text(), "set x")

    def test_halts_after_three_failed_reviews(self):
        result, agents = _run([FAIL, FAIL, FAIL])
        assert not result.passed and not result.reviewer_passed
        assert result.attempts == 3
        assert result.debug_rounds == 2
        assert "3 failed checks" in result.stop_reason
        agents["tester"].write_tests.assert_not_called()

    def test_last_attempt_passes_review_but_fails_tests(self):
        result, _ = _run([FAIL, FAIL, PASS], [TESTS_FAIL])
        assert result.reviewer_passed and not result.tests_passed
        assert not result.passed
        assert "failed tests" in result.stop_reason

    def test_syntax_error_skips_the_reviewer(self):
        classes, agents = _mocks([PASS], [TESTS_PASS], code="def broken(:", fixes=["x = 2"])
        with patch.multiple(pipeline, **classes):
            result = run_pipeline("set x")
        assert agents["reviewer"].review.call_count == 1  # only the fixed code was reviewed
        assert result.review_verdicts == [False, True]
        assert result.passed

    def test_explain_is_off_by_default(self):
        result, agents = _run([PASS], [TESTS_PASS])
        assert result.explanation == ""
        agents["explainer"].explain.assert_not_called()

    def test_explain_on_request(self):
        result, _ = _run([PASS], [TESTS_PASS], explain=True)
        assert result.explanation == "Sets x."


SCENARIOS = [
    ([PASS], [TESTS_PASS]),
    ([FAIL, PASS], [TESTS_PASS]),
    ([PASS, PASS], [TESTS_FAIL, TESTS_PASS]),
    ([FAIL, FAIL, FAIL], []),
    ([FAIL, FAIL, PASS], [TESTS_FAIL]),
    ([PASS, PASS, PASS], [TESTS_FAIL, TESTS_FAIL, TESTS_FAIL]),
]


@pytest.mark.parametrize("reviews,test_results", SCENARIOS)
def test_same_loop_as_run_full_pipeline(reviews, test_results, monkeypatch, tmp_path):
    """Both pipelines, given the same scripted outcomes, call the agents the same way."""
    monkeypatch.setenv("CODEAGENT_OUTPUT_DIR", str(tmp_path))

    classes, ours = _mocks(reviews, test_results)
    with patch.multiple(pipeline, **classes):
        result = run_pipeline("set x")

    classes, theirs = _mocks(reviews, test_results)
    with patch.multiple(plugin_server, **classes):
        message = plugin_server.run_full_pipeline("set x", "out.py")

    for agent, method in [("reviewer", "review"), ("tester", "write_tests"), ("debugger", "fix")]:
        ours_calls = getattr(ours[agent], method).call_args_list
        theirs_calls = getattr(theirs[agent], method).call_args_list
        assert ours_calls == theirs_calls, f"{agent}.{method} differs"
    assert result.passed == message.startswith("✅")


def test_end_to_end_with_mocked_anthropic():
    """Real agents and the real test runner; only the Anthropic API is mocked."""
    def reply(text):
        block = MagicMock()
        block.type, block.text = "text", text
        response = MagicMock()
        response.content, response.stop_reason = [block], "end_turn"
        return response

    code = "def add(a, b):\n    return a + b\n"
    tests = "from solution import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    replies = [
        reply(f"```python\n{code}```"),                               # Coder
        reply(json.dumps({"verdict": "PASS", "issues": []})),        # Reviewer
        reply(tests),                                                 # Tester
    ]
    with patch("codeagent_mcp.base.anthropic.Anthropic") as client_cls:
        client_cls.return_value.beta.messages.create.side_effect = replies
        result = run_pipeline("Write add(a, b) that returns a + b.")
    assert result.passed
    assert result.attempts == 1
    assert "def add" in result.final_code


class TestDisputes:
    DISPUTE = Dispute("returns 404 for PUT", "the draft returns 405; checked the handler")

    def _run(self, reviews, test_results, debug_results, allow_disputes=True):
        classes, agents = _mocks(reviews, test_results)
        agents["debugger"].fix_or_dispute.side_effect = list(debug_results)
        with patch.multiple(pipeline, **classes):
            return run_pipeline("set x", allow_disputes=allow_disputes), agents

    def test_off_by_default_uses_fix(self):
        result, agents = _run([FAIL, PASS], [TESTS_PASS])
        agents["debugger"].fix_or_dispute.assert_not_called()
        assert result.disputes == []

    def test_disputes_reach_the_next_review_and_the_tester(self):
        result, agents = self._run([FAIL, PASS], [TESTS_PASS], [DebugResult("x = 1", [self.DISPUTE])])
        assert result.passed
        assert result.disputes == [self.DISPUTE]
        assert result.final_code == "x = 1"   # disputed, so unchanged
        second = agents["reviewer"].review.call_args_list[1]
        assert second.kwargs["disputes"] == [self.DISPUTE]
        assert agents["tester"].write_tests.call_args.kwargs["disputes"] == [self.DISPUTE]

    def test_a_dispute_alone_does_not_pass_code(self):
        result, _ = self._run(
            [FAIL, FAIL, FAIL], [],
            [DebugResult("x = 1", [self.DISPUTE]), DebugResult("x = 1", [self.DISPUTE])],
        )
        assert not result.passed
        assert len(result.disputes) == 2

    def test_fixes_are_applied_too(self):
        result, agents = self._run([PASS, PASS], [TESTS_FAIL, TESTS_PASS], [DebugResult("x = 2", [])])
        assert result.passed and result.final_code == "x = 2"
        agents["debugger"].fix_or_dispute.assert_called_once_with("x = 1", TESTS_FAIL.as_text(), "set x")

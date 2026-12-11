"""The eval's scorers and dataset. No API calls and no weave import needed."""
import os
from unittest.mock import patch

import pytest

os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-for-unit-tests")

from codeagent_mcp.pipeline import PipelineResult
from evals import weave_eval
from evals.weave_eval import (
    TASKS, debug_iterations, passes_hidden_test, reviewer_passed_first_try, run_codeagent,
)

# A small self-contained task for testing the scorers themselves
PALINDROME_TEST = (
    "from solution import is_palindrome\n\n"
    "def test_is_palindrome():\n"
    "    assert is_palindrome('A man, a plan, a canal: Panama')\n"
    "    assert is_palindrome('')\n"
    "    assert not is_palindrome('hello')\n"
)
PALINDROME = (
    "def is_palindrome(s):\n"
    "    t = [c.lower() for c in s if c.isalnum()]\n"
    "    return t == t[::-1]\n"
)


def test_the_suite_is_the_heavy_suite():
    from evals.heavy_tasks import HEAVY_TASKS
    assert TASKS is HEAVY_TASKS


class TestPassesHiddenTest:
    TEST = PALINDROME_TEST

    def test_wrong_code_fails_with_pytest_output(self):
        score = passes_hidden_test({"final_code": "def is_palindrome(s):\n    return True\n"}, self.TEST)
        assert score["passed"] is False
        assert "assert" in score["detail"]

    def test_code_in_markdown_fences_is_extracted(self):
        fenced = "Here you go:\n```python\n" + PALINDROME + "```\n"
        assert passes_hidden_test({"final_code": fenced}, self.TEST)["passed"] is True

    def test_syntax_error_fails(self):
        score = passes_hidden_test({"final_code": "def is_palindrome(s:\n"}, self.TEST)
        assert score["passed"] is False
        assert "does not parse" in score["detail"]

    def test_infinite_loop_times_out(self, monkeypatch):
        monkeypatch.setattr(weave_eval, "HIDDEN_TEST_TIMEOUT", 2)
        loop = "def is_palindrome(s):\n    while True:\n        pass\n"
        score = passes_hidden_test({"final_code": loop}, self.TEST)
        assert score["passed"] is False
        assert "timed out" in score["detail"]

    def test_pipeline_error_fails_and_keeps_the_error(self):
        score = passes_hidden_test({"final_code": "", "error": "AgentResponseError: cut off"}, self.TEST)
        assert score["passed"] is False
        assert "AgentResponseError" in score["detail"]

    def test_missing_output_fails(self):
        assert passes_hidden_test(None, self.TEST)["passed"] is False


class TestOtherScorers:
    def test_reviewer_first_try(self):
        assert reviewer_passed_first_try({"first_review_passed": True}) == {"passed": True}
        assert reviewer_passed_first_try({"first_review_passed": False}) == {"passed": False}
        assert reviewer_passed_first_try({"error": "boom"}) == {"passed": False}
        assert reviewer_passed_first_try(None) == {"passed": False}

    def test_debug_iterations(self):
        assert debug_iterations({"debug_rounds": 2}) == {"debug_rounds": 2}
        assert debug_iterations({"debug_rounds": 0}) == {"debug_rounds": 0}
        assert debug_iterations({"error": "boom"}) == {"debug_rounds": 0}


class TestRunCodeagent:
    def test_returns_pipeline_fields(self):
        result = PipelineResult(
            final_code="x = 1", attempts=2, reviewer_passed=True, first_review_passed=False,
            tests_passed=True, debug_rounds=1, stop_reason="ok", review_verdicts=[False, True],
        )
        with patch("codeagent_mcp.pipeline.run_pipeline", return_value=result) as run:
            out = run_codeagent("p")
        assert run.call_args.kwargs == {"allow_disputes": False}
        assert out["final_code"] == "x = 1"
        assert out["attempts"] == 2 and out["debug_rounds"] == 1
        assert out["first_review_passed"] is False
        assert out["pipeline_passed"] is True
        assert out["error"] == ""

    def test_crash_is_recorded_not_raised(self):
        with patch("codeagent_mcp.pipeline.run_pipeline", side_effect=RuntimeError("API down")):
            out = run_codeagent("p")
        assert out["final_code"] == ""
        assert out["error"] == "RuntimeError: API down"


def test_report_counts_failures():
    tasks = TASKS[:2]
    rows = {
        tasks[0]["task_id"]: {
            "output": {"first_review_passed": True, "debug_rounds": 0, "attempts": 1, "pipeline_passed": True},
            "hidden_test": {"passed": True},
        },
        tasks[1]["task_id"]: {
            "output": {"error": "RuntimeError: API down", "final_code": ""},
            "hidden_test": {"passed": False, "detail": "no code produced"},
        },
    }
    report = weave_eval._report(tasks, rows)
    assert "hidden tests passed:        1/2" in report["text"]
    assert "reviewer PASS on attempt 1: 1/2" in report["text"]
    assert "RuntimeError: API down" in report["text"]
    assert [t["hidden_test_passed"] for t in report["tasks"]] == [True, False]


def test_main_refuses_without_keys(monkeypatch, capsys):
    monkeypatch.setattr(weave_eval, "load_dotenv", lambda: None)
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    assert weave_eval.main([]) == 2
    assert "WANDB_API_KEY" in capsys.readouterr().err


def test_run_codeagent_passes_the_disputes_flag():
    result = PipelineResult(
        final_code="x = 1", attempts=1, reviewer_passed=True, first_review_passed=True,
        tests_passed=True, debug_rounds=0, stop_reason="ok",
    )
    with patch("codeagent_mcp.pipeline.run_pipeline", return_value=result) as run:
        out = run_codeagent("p", allow_disputes=True)
    assert run.call_args.kwargs == {"allow_disputes": True}
    assert out["disputes"] == []

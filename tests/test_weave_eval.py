"""The eval's scorers and dataset. No API calls and no weave import needed."""
import os
import re
from unittest.mock import patch

import pytest

os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-for-unit-tests")

from codeagent_mcp.pipeline import PipelineResult
from evals import weave_eval
from evals.weave_eval import (
    TASKS, debug_iterations, passes_hidden_test, reviewer_passed_first_try, run_codeagent,
)

# Known-good solutions: every hidden test must pass on these, or the test
# itself is wrong and would count a correct agent as failing.
REFERENCE = {
    "is_palindrome": (
        "def is_palindrome(s):\n"
        "    t = [c.lower() for c in s if c.isalnum()]\n"
        "    return t == t[::-1]\n"
    ),
    "fizzbuzz": (
        "def fizzbuzz(n):\n"
        "    return ['FizzBuzz' if i % 15 == 0 else 'Fizz' if i % 3 == 0 else "
        "'Buzz' if i % 5 == 0 else str(i) for i in range(1, n + 1)]\n"
    ),
    "word_frequencies": (
        "import re\n"
        "from collections import Counter\n"
        "def word_frequencies(text):\n"
        "    return dict(Counter(w.lower() for w in re.findall('[A-Za-z]+', text)))\n"
    ),
    "flatten": (
        "def flatten(nested):\n"
        "    out = []\n"
        "    for x in nested:\n"
        "        out.extend(flatten(x) if isinstance(x, list) else [x])\n"
        "    return out\n"
    ),
    "merge_intervals": (
        "def merge_intervals(intervals):\n"
        "    out = []\n"
        "    for s, e in sorted(intervals):\n"
        "        if out and s <= out[-1][1]:\n"
        "            out[-1][1] = max(out[-1][1], e)\n"
        "        else:\n"
        "            out.append([s, e])\n"
        "    return out\n"
    ),
    "roman_to_int": (
        "def roman_to_int(s):\n"
        "    v = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100, 'D': 500, 'M': 1000}\n"
        "    total = 0\n"
        "    for a, b in zip(s, s[1:] + ' '):\n"
        "        total += -v[a] if b != ' ' and v[a] < v[b] else v[a]\n"
        "    return total\n"
    ),
    "chunk": (
        "def chunk(items, size):\n"
        "    if size < 1:\n"
        "        raise ValueError('size must be at least 1')\n"
        "    return [items[i:i + size] for i in range(0, len(items), size)]\n"
    ),
    "is_balanced": (
        "def is_balanced(s):\n"
        "    pairs = {')': '(', ']': '[', '}': '{'}\n"
        "    stack = []\n"
        "    for c in s:\n"
        "        if c in '([{':\n"
        "            stack.append(c)\n"
        "        elif c in pairs:\n"
        "            if not stack or stack.pop() != pairs[c]:\n"
        "                return False\n"
        "    return not stack\n"
    ),
    "rle_encode": (
        "from itertools import groupby\n"
        "def rle_encode(s):\n"
        "    return ''.join(f'{k}{len(list(g))}' for k, g in groupby(s))\n"
    ),
    "second_largest": (
        "def second_largest(nums):\n"
        "    d = sorted(set(nums))\n"
        "    return d[-2] if len(d) >= 2 else None\n"
    ),
}


class TestDataset:
    def test_has_8_to_10_tasks_with_unique_ids(self):
        ids = [t["task_id"] for t in TASKS]
        assert 8 <= len(ids) <= 10
        assert len(set(ids)) == len(ids)

    def test_every_task_has_a_reference_solution(self):
        assert set(REFERENCE) == {t["task_id"] for t in TASKS}

    @pytest.mark.parametrize("task", TASKS, ids=lambda t: t["task_id"])
    def test_prompt_names_the_function_the_test_imports(self, task):
        imported = re.search(r"from solution import (\w+)", task["test"]).group(1)
        assert f"{imported}(" in task["prompt"]

    @pytest.mark.parametrize("task", TASKS, ids=lambda t: t["task_id"])
    def test_hidden_test_passes_on_reference_solution(self, task):
        score = passes_hidden_test({"final_code": REFERENCE[task["task_id"]]}, task["test"])
        assert score == {"passed": True, "detail": ""}


class TestPassesHiddenTest:
    TEST = TASKS[0]["test"]  # is_palindrome

    def test_wrong_code_fails_with_pytest_output(self):
        score = passes_hidden_test({"final_code": "def is_palindrome(s):\n    return True\n"}, self.TEST)
        assert score["passed"] is False
        assert "assert" in score["detail"]

    def test_code_in_markdown_fences_is_extracted(self):
        fenced = "Here you go:\n```python\n" + REFERENCE["is_palindrome"] + "```\n"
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
        with patch("codeagent_mcp.pipeline.run_pipeline", return_value=result):
            out = run_codeagent("p")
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

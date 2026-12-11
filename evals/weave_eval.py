"""
Weave evaluation of the CodeAgent pipeline on 10 small Python tasks.

Each task is a prompt plus a hidden pytest test the agents never see. The
model under test is run_pipeline(): Coder, then Reviewer / Tester / Debugger
for up to 3 attempts. Scorers:

  passes_hidden_test           the final code passes the task's own test, run
                               in a subprocess with a timeout
  reviewer_passed_first_try    the Reviewer said PASS on attempt 1
  debug_iterations             how many Debugger rounds the pipeline used

Run (makes real Anthropic API calls and logs to W&B Weave):

    pip install -e ".[tracing]"
    python -m evals.weave_eval            # all tasks
    python -m evals.weave_eval --limit 2  # first 2 tasks, for a cheap smoke run
    python -m evals.weave_eval --model claude-sonnet-5-5 --effort medium  # cheaper run
    python -m evals.weave_eval --suite hard   # 10 edge-case tasks from evals/hard_tasks.py

Needs ANTHROPIC_API_KEY and WANDB_API_KEY (from the environment or .env).
The scorers import nothing from weave, so the unit tests run without it.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

from dotenv import load_dotenv

from codeagent_mcp.specialized import run_tests

HIDDEN_TEST_TIMEOUT = 10  # seconds per task's hidden test
RESULTS_DIR = Path(__file__).parent / "results"

TASKS = [
    {
        "task_id": "is_palindrome",
        "prompt": (
            "Write a Python function is_palindrome(s: str) -> bool that returns True if s "
            "reads the same forwards and backwards, ignoring case and ignoring every "
            "character that is not a letter or a digit. The empty string is a palindrome."
        ),
        "test": (
            "from solution import is_palindrome\n\n"
            "def test_is_palindrome():\n"
            "    assert is_palindrome('A man, a plan, a canal: Panama')\n"
            "    assert is_palindrome(\"No 'x' in Nixon\")\n"
            "    assert is_palindrome('')\n"
            "    assert is_palindrome('12321')\n"
            "    assert not is_palindrome('hello')\n"
            "    assert not is_palindrome('123ab')\n"
        ),
    },
    {
        "task_id": "fizzbuzz",
        "prompt": (
            "Write a Python function fizzbuzz(n: int) -> list[str] that returns a list for the "
            "numbers 1 to n inclusive: 'FizzBuzz' for multiples of 15, 'Fizz' for other "
            "multiples of 3, 'Buzz' for other multiples of 5, and the number as a string "
            "otherwise. fizzbuzz(0) returns an empty list."
        ),
        "test": (
            "from solution import fizzbuzz\n\n"
            "def test_fizzbuzz():\n"
            "    assert fizzbuzz(0) == []\n"
            "    assert fizzbuzz(5) == ['1', '2', 'Fizz', '4', 'Buzz']\n"
            "    out = fizzbuzz(30)\n"
            "    assert len(out) == 30\n"
            "    assert out[14] == 'FizzBuzz' and out[29] == 'FizzBuzz'\n"
            "    assert out[8] == 'Fizz' and out[9] == 'Buzz' and out[10] == '11'\n"
        ),
    },
    {
        "task_id": "word_frequencies",
        "prompt": (
            "Write a Python function word_frequencies(text: str) -> dict[str, int] that counts "
            "words case-insensitively. A word is a maximal run of ASCII letters a-z or A-Z; "
            "every other character separates words. Keys are lowercase. Return an empty dict "
            "when there are no words."
        ),
        "test": (
            "from solution import word_frequencies\n\n"
            "def test_word_frequencies():\n"
            "    assert word_frequencies(\"Hello, hello world! It's\") == "
            "{'hello': 2, 'world': 1, 'it': 1, 's': 1}\n"
            "    assert word_frequencies('') == {}\n"
            "    assert word_frequencies('123 !!') == {}\n"
            "    assert word_frequencies('a1b a') == {'a': 2, 'b': 1}\n"
        ),
    },
    {
        "task_id": "flatten",
        "prompt": (
            "Write a Python function flatten(nested: list) -> list that flattens arbitrarily "
            "nested lists into one flat list, keeping the original left-to-right order. Only "
            "list objects are flattened: strings, tuples and every other value are kept as "
            "single items."
        ),
        "test": (
            "from solution import flatten\n\n"
            "def test_flatten():\n"
            "    assert flatten([1, [2, [3, [4]]], 5]) == [1, 2, 3, 4, 5]\n"
            "    assert flatten([]) == []\n"
            "    assert flatten([[], [[]]]) == []\n"
            "    assert flatten(['ab', (1, 2), [None]]) == ['ab', (1, 2), None]\n"
        ),
    },
    {
        "task_id": "merge_intervals",
        "prompt": (
            "Write a Python function merge_intervals(intervals: list[list[int]]) -> "
            "list[list[int]] that merges overlapping intervals. Each interval is a [start, end] "
            "list with start <= end. Intervals that only touch, such as [1, 4] and [4, 5], also "
            "merge. The input may be unsorted. Return a list of [start, end] lists sorted by "
            "start."
        ),
        "test": (
            "from solution import merge_intervals\n\n"
            "def test_merge_intervals():\n"
            "    assert merge_intervals([[1, 3], [2, 6], [8, 10], [15, 18]]) == "
            "[[1, 6], [8, 10], [15, 18]]\n"
            "    assert merge_intervals([[1, 4], [4, 5]]) == [[1, 5]]\n"
            "    assert merge_intervals([]) == []\n"
            "    assert merge_intervals([[5, 6], [1, 2]]) == [[1, 2], [5, 6]]\n"
            "    assert merge_intervals([[1, 10], [2, 3]]) == [[1, 10]]\n"
        ),
    },
    {
        "task_id": "roman_to_int",
        "prompt": (
            "Write a Python function roman_to_int(s: str) -> int that converts a valid "
            "uppercase Roman numeral between 1 and 3999 to an integer, including subtractive "
            "forms such as IV, IX, XL, XC, CD and CM."
        ),
        "test": (
            "from solution import roman_to_int\n\n"
            "def test_roman_to_int():\n"
            "    assert roman_to_int('III') == 3\n"
            "    assert roman_to_int('IV') == 4\n"
            "    assert roman_to_int('IX') == 9\n"
            "    assert roman_to_int('LVIII') == 58\n"
            "    assert roman_to_int('MCMXCIV') == 1994\n"
            "    assert roman_to_int('MMMCMXCIX') == 3999\n"
        ),
    },
    {
        "task_id": "chunk",
        "prompt": (
            "Write a Python function chunk(items: list, size: int) -> list[list] that splits "
            "items into consecutive lists of length size; the last list may be shorter. "
            "Raise ValueError if size is less than 1."
        ),
        "test": (
            "import pytest\n"
            "from solution import chunk\n\n"
            "def test_chunk():\n"
            "    assert chunk([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]\n"
            "    assert chunk([1, 2, 3], 3) == [[1, 2, 3]]\n"
            "    assert chunk([], 3) == []\n"
            "    with pytest.raises(ValueError):\n"
            "        chunk([1], 0)\n"
            "    with pytest.raises(ValueError):\n"
            "        chunk([1], -2)\n"
        ),
    },
    {
        "task_id": "is_balanced",
        "prompt": (
            "Write a Python function is_balanced(s: str) -> bool that returns True if the "
            "brackets (), [] and {} in s are balanced and correctly nested. Ignore every other "
            "character. The empty string is balanced."
        ),
        "test": (
            "from solution import is_balanced\n\n"
            "def test_is_balanced():\n"
            "    assert is_balanced('([]{})')\n"
            "    assert is_balanced('a(b)c')\n"
            "    assert is_balanced('')\n"
            "    assert not is_balanced('([)]')\n"
            "    assert not is_balanced('((')\n"
            "    assert not is_balanced(')(')\n"
        ),
    },
    {
        "task_id": "rle_encode",
        "prompt": (
            "Write a Python function rle_encode(s: str) -> str that run-length encodes s: each "
            "run of the same character becomes the character followed by the run length in "
            "decimal, so 'aaabcc' becomes 'a3b1c2'. The empty string encodes to ''."
        ),
        "test": (
            "from solution import rle_encode\n\n"
            "def test_rle_encode():\n"
            "    assert rle_encode('aaabcc') == 'a3b1c2'\n"
            "    assert rle_encode('') == ''\n"
            "    assert rle_encode('abc') == 'a1b1c1'\n"
            "    assert rle_encode('z' * 12) == 'z12'\n"
            "    assert rle_encode('aab') == 'a2b1'\n"
        ),
    },
    {
        "task_id": "second_largest",
        "prompt": (
            "Write a Python function second_largest(nums: list[int]) -> int | None that returns "
            "the second largest distinct value in nums, or None if nums has fewer than two "
            "distinct values."
        ),
        "test": (
            "from solution import second_largest\n\n"
            "def test_second_largest():\n"
            "    assert second_largest([3, 1, 4, 4, 5]) == 4\n"
            "    assert second_largest([5, 5]) is None\n"
            "    assert second_largest([]) is None\n"
            "    assert second_largest([7]) is None\n"
            "    assert second_largest([-1, -2]) == -2\n"
        ),
    },
]


def _suites() -> dict[str, list[dict]]:
    from evals.hard_tasks import HARD_TASKS
    return {"easy": TASKS, "hard": HARD_TASKS}


# ── Scorers ───────────────────────────────────────────────────────────────────
# Each receives the model output (a dict from run_codeagent) plus the dataset
# columns it names. A pipeline that crashed has output["error"] set and no code.

def passes_hidden_test(output: dict, test: str) -> dict:
    """Does the final code pass the task's own test? Run in a subprocess with a timeout."""
    code = (output or {}).get("final_code") or ""
    if not code.strip():
        return {"passed": False, "detail": "no code produced: " + str((output or {}).get("error", ""))[:300]}
    result = run_tests(code, test, timeout=HIDDEN_TEST_TIMEOUT)
    return {"passed": result.passed, "detail": "" if result.passed else result.output[-1500:]}


def reviewer_passed_first_try(output: dict) -> dict:
    """Did the Reviewer say PASS on attempt 1?"""
    return {"passed": bool((output or {}).get("first_review_passed", False))}


def debug_iterations(output: dict) -> dict:
    """How many Debugger rounds the pipeline used (0 to 2)."""
    return {"debug_rounds": int((output or {}).get("debug_rounds", 0))}


# ── Model under test ──────────────────────────────────────────────────────────

def run_codeagent(prompt: str) -> dict:
    """Run the pipeline on one prompt. Errors become part of the output, so a
    crash is scored as a failure instead of dropping the task."""
    from codeagent_mcp.pipeline import run_pipeline

    started = time.monotonic()
    try:
        result = run_pipeline(prompt)
        output = asdict(result)
        output["pipeline_passed"] = result.passed
        output["error"] = ""
    except Exception as e:
        output = {"final_code": "", "error": f"{type(e).__name__}: {e}"}
    output["seconds"] = round(time.monotonic() - started, 1)
    return output


def _models_in_use() -> dict:
    """The model each agent will use, from the same env vars the agents read."""
    from codeagent_mcp.base import DEFAULT_MODEL
    return {
        "coder": os.getenv("CODER_MODEL", "claude-opus-5-5"),
        "reviewer": os.getenv("REVIEWER_MODEL", "claude-opus-5-5"),
        "tester": os.getenv("TESTER_MODEL", "claude-opus-5-5"),
        "debugger": os.getenv("DEBUGGER_MODEL", DEFAULT_MODEL),
        "effort": os.getenv("CODEAGENT_EFFORT") or "agent defaults (high)",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--limit", type=int, default=None, help="only run the first N tasks")
    parser.add_argument("--suite", choices=sorted(SUITES), default="easy",
                        help="easy: textbook tasks; hard: edge-case tasks (evals/hard_tasks.py)")
    parser.add_argument("--model", help="use this model for every agent (sets CODER_MODEL etc.)")
    parser.add_argument("--effort", help="effort for every agent: low, medium, high, xhigh, max")
    args = parser.parse_args(argv)
    if args.model:
        for var in ("CODER_MODEL", "REVIEWER_MODEL", "TESTER_MODEL", "DEBUGGER_MODEL"):
            os.environ[var] = args.model
    if args.effort:
        os.environ["CODEAGENT_EFFORT"] = args.effort

    load_dotenv()
    missing = [k for k in ("ANTHROPIC_API_KEY", "WANDB_API_KEY") if not os.getenv(k)]
    if missing:
        print(f"Missing {', '.join(missing)}: set it in .env or the environment.", file=sys.stderr)
        return 2
    # Parallel tasks each make several API calls; keep it modest to avoid 429s
    os.environ.setdefault("WEAVE_PARALLELISM", "4")
    try:
        import weave
    except ImportError:
        print('weave is not installed: pip install -e ".[tracing]"', file=sys.stderr)
        return 2

    from codeagent_mcp import tracing

    client = tracing.get_weave()  # weave.init("codeagent"), shared with the agent traces
    if client is None:
        print("weave.init failed; see the warning above.", file=sys.stderr)
        return 1

    suite = SUITES[args.suite]
    tasks = suite[: args.limit] if args.limit else suite
    rows: dict[str, dict] = {}

    # Wrap as ops so the eval UI shows them; record per-task results for the local report
    def model(task_id: str, prompt: str) -> dict:
        output = run_codeagent(prompt)
        rows.setdefault(task_id, {})["output"] = output
        return output

    def hidden_test_scorer(task_id: str, output: dict, test: str) -> dict:
        score = passes_hidden_test(output, test)
        rows.setdefault(task_id, {})["hidden_test"] = score
        return score

    evaluation = weave.Evaluation(
        name="codeagent-hidden-tests" + ("" if args.suite == "easy" else f"-{args.suite}"),
        dataset=weave.Dataset(
            name="codeagent-tasks" + ("" if args.suite == "easy" else f"-{args.suite}"), rows=tasks
        ),
        scorers=[
            weave.op(hidden_test_scorer, name="passes_hidden_test"),
            weave.op(reviewer_passed_first_try),
            weave.op(debug_iterations),
        ],
        metadata={"models": _models_in_use(), "max_attempts": 3, "tasks": len(tasks), "suite": args.suite},
    )
    summary = asyncio.run(evaluation.evaluate(weave.op(model, name="codeagent_pipeline")))

    report = _report(tasks, rows)
    print("\n" + report["text"])
    RESULTS_DIR.mkdir(exist_ok=True)
    out_file = RESULTS_DIR / f"run-{args.suite}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out_file.write_text(json.dumps({"summary": summary, "tasks": report["tasks"]}, indent=2, default=str))
    print(f"\nPer-task results saved to {out_file}")
    return 0


def _report(tasks: list[dict], rows: dict[str, dict]) -> dict:
    """A plain-text table of what was measured, failures included."""
    lines = [f"{'task':<18} {'hidden test':<12} {'review@1':<9} {'debug':<6} {'attempts':<9} {'secs':<6} note"]
    per_task = []
    for task in tasks:
        row = rows.get(task["task_id"], {})
        out = row.get("output", {})
        hidden = row.get("hidden_test", {})
        note = out.get("error") or ("" if out.get("pipeline_passed") else out.get("stop_reason", ""))
        lines.append(
            f"{task['task_id']:<18} {'PASS' if hidden.get('passed') else 'FAIL':<12} "
            f"{'PASS' if out.get('first_review_passed') else 'FAIL':<9} "
            f"{out.get('debug_rounds', '-')!s:<6} {out.get('attempts', '-')!s:<9} "
            f"{out.get('seconds', '-')!s:<6} {note[:80]}"
        )
        per_task.append({
            "task_id": task["task_id"],
            "hidden_test_passed": bool(hidden.get("passed")),
            "hidden_test_detail": hidden.get("detail", ""),
            **{k: v for k, v in out.items()},
        })
    n = len(tasks)
    passed = sum(t["hidden_test_passed"] for t in per_task)
    first = sum(bool(t.get("first_review_passed")) for t in per_task)
    debug = sum(int(t.get("debug_rounds") or 0) for t in per_task)
    lines.append("")
    lines.append(f"hidden tests passed:        {passed}/{n}")
    lines.append(f"reviewer PASS on attempt 1: {first}/{n}")
    lines.append(f"debug rounds used (total):  {debug}  (mean {debug / n:.2f})")
    return {"text": "\n".join(lines), "tasks": per_task}


SUITES = _suites()


if __name__ == "__main__":
    sys.exit(main())

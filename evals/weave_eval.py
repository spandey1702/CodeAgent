"""
Weave evaluation of the CodeAgent pipeline on the heavy task suite.

The tasks (evals/heavy_tasks.py) are whole components: a REST-style API, an
expression parser, a thread-safe ledger, a rate limiter, retry with backoff,
dependency ordering, a JSON diff, query-string parsing and small mini
projects. Each is a prompt plus a hidden pytest test the agents never see.
The model under test is run_pipeline(): Coder, then Reviewer / Tester /
Debugger for up to 3 attempts. Scorers:

  passes_hidden_test           the final code passes the task's own test, run
                               in a subprocess with a timeout
  reviewer_passed_first_try    the Reviewer said PASS on attempt 1
  debug_iterations             how many Debugger rounds the pipeline used

Run (makes real Anthropic API calls and logs to W&B Weave):

    pip install -e ".[tracing]"
    python -m evals.weave_eval --limit 1  # one task, a cheap smoke run
    python -m evals.weave_eval --model claude-sonnet-5-5 --effort medium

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

HIDDEN_TEST_TIMEOUT = 20  # seconds per task's hidden test (the ledger test runs threads)
RESULTS_DIR = Path(__file__).parent / "results"

from evals.heavy_tasks import HEAVY_TASKS as TASKS  # noqa: E402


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

def run_codeagent(prompt: str, allow_disputes: bool = False) -> dict:
    """Run the pipeline on one prompt. Errors become part of the output, so a
    crash is scored as a failure instead of dropping the task."""
    from codeagent_mcp.pipeline import run_pipeline

    started = time.monotonic()
    try:
        result = run_pipeline(prompt, allow_disputes=allow_disputes)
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
    parser.add_argument("--model", help="use this model for every agent (sets CODER_MODEL etc.)")
    parser.add_argument("--effort", help="effort for every agent: low, medium, high, xhigh, max")
    parser.add_argument("--disputes", action="store_true",
                        help="let the Debugger push back on findings it can show are wrong")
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

    tasks = TASKS[: args.limit] if args.limit else TASKS
    rows: dict[str, dict] = {}

    # Wrap as ops so the eval UI shows them; record per-task results for the local report
    def model(task_id: str, prompt: str) -> dict:
        output = run_codeagent(prompt, allow_disputes=args.disputes)
        rows.setdefault(task_id, {})["output"] = output
        return output

    def hidden_test_scorer(task_id: str, output: dict, test: str) -> dict:
        score = passes_hidden_test(output, test)
        rows.setdefault(task_id, {})["hidden_test"] = score
        return score

    evaluation = weave.Evaluation(
        name="codeagent-hidden-tests-heavy" + ("-disputes" if args.disputes else ""),
        dataset=weave.Dataset(name="codeagent-heavy-tasks", rows=tasks),
        scorers=[
            weave.op(hidden_test_scorer, name="passes_hidden_test"),
            weave.op(reviewer_passed_first_try),
            weave.op(debug_iterations),
        ],
        metadata={"models": _models_in_use(), "max_attempts": 3, "tasks": len(tasks), "suite": "heavy",
                  "allow_disputes": args.disputes},
    )
    summary = asyncio.run(evaluation.evaluate(weave.op(model, name="codeagent_pipeline")))

    report = _report(tasks, rows)
    print("\n" + report["text"])
    RESULTS_DIR.mkdir(exist_ok=True)
    out_file = RESULTS_DIR / f"run-heavy-{time.strftime('%Y%m%d-%H%M%S')}.json"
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
    disputes = sum(len(t.get("disputes") or []) for t in per_task)
    deploy = sum(bool(t.get("pipeline_passed")) for t in per_task)
    lines.append(f"pipeline would deploy:      {deploy}/{n}")
    lines.append(f"disputes raised (total):    {disputes}")
    return {"text": "\n".join(lines), "tasks": per_task}


if __name__ == "__main__":
    sys.exit(main())

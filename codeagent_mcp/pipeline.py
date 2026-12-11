"""
Non-interactive pipeline that returns structured data instead of a message.

run_pipeline() runs the same loop as run_full_pipeline in plugin_server.py:
generate, then up to MAX_ATTEMPTS checks, each one a syntax check plus a
review, with agent-written tests on a reviewer PASS. Any failure goes to the
Debugger. It does not deploy, and explains only when asked to, so evals and
scripts can read the outcome without parsing text or writing files.

plugin_server.py is unchanged. If its loop changes, change this one to match.
"""
import logging
from dataclasses import dataclass, field

from .specialized import (
    CoderAgent, DebuggerAgent, ExplainerAgent, ReviewerAgent, Review, TesterAgent,
    run_tests, syntax_error,
)

MAX_ATTEMPTS = 3   # same as plugin_server.MAX_REVIEWS: at most 2 debug rounds

logger = logging.getLogger("Pipeline")


@dataclass
class PipelineResult:
    final_code: str
    attempts: int                  # checks run, 1..MAX_ATTEMPTS
    reviewer_passed: bool          # the reviewer's verdict on the final code
    first_review_passed: bool      # the reviewer said PASS on attempt 1
    tests_passed: bool             # the Tester's own tests passed on the final code
    debug_rounds: int              # Debugger calls made
    stop_reason: str
    review_verdicts: list[bool] = field(default_factory=list)  # one per attempt
    explanation: str = ""

    @property
    def passed(self) -> bool:
        """Review and tests both passed: what run_full_pipeline would deploy."""
        return self.reviewer_passed and self.tests_passed


def _check(code: str, requirements: str, reviewer: ReviewerAgent) -> Review:
    """Syntax first (free and certain), then the reviewer. Same as plugin_server._check."""
    error = syntax_error(code)
    if error:
        logger.info(f"Syntax check failed: {error}")
        return Review(passed=False, issues=[f"The code does not parse: {error}"])
    return reviewer.review(code, requirements)


def run_pipeline(prompt: str, explain: bool = False, max_attempts: int = MAX_ATTEMPTS) -> PipelineResult:
    """Generate code for prompt, check and debug it, and return what happened."""
    coder, reviewer, tester, debugger = CoderAgent(), ReviewerAgent(), TesterAgent(), DebuggerAgent()

    current_code = coder.generate_response(prompt)
    verdicts: list[bool] = []
    debug_rounds = 0

    def result(attempt: int, review: Review, tests_passed: bool, stop_reason: str) -> PipelineResult:
        explanation = ExplainerAgent().explain(current_code) if explain else ""
        return PipelineResult(
            final_code=current_code,
            attempts=attempt,
            reviewer_passed=review.passed,
            first_review_passed=verdicts[0],
            tests_passed=tests_passed,
            debug_rounds=debug_rounds,
            stop_reason=stop_reason,
            review_verdicts=list(verdicts),
            explanation=explanation,
        )

    for attempt in range(1, max_attempts + 1):
        review = _check(current_code, prompt, reviewer)
        verdicts.append(review.passed)

        if review.passed:
            test_code = tester.write_tests(current_code, prompt)
            test_result = run_tests(current_code, test_code)
            if test_result.passed:
                return result(attempt, review, True, f"Passed review and tests on attempt {attempt}.")
            if attempt == max_attempts:
                return result(
                    attempt, review, False,
                    f"Halted after {max_attempts} attempts: the last one passed review but failed tests.",
                )
            current_code = debugger.fix(current_code, test_result.as_text(), prompt)
            debug_rounds += 1
            continue

        if attempt == max_attempts:
            return result(attempt, review, False, f"Halted after {max_attempts} failed checks.")
        current_code = debugger.fix(current_code, review.as_text(), prompt)
        debug_rounds += 1

    raise ValueError("max_attempts must be at least 1")

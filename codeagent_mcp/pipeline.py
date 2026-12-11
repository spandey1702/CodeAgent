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
    CoderAgent, DebuggerAgent, Dispute, ExplainerAgent, ReviewerAgent, Review, TesterAgent,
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
    disputes: list[Dispute] = field(default_factory=list)  # only with allow_disputes

    @property
    def passed(self) -> bool:
        """Review and tests both passed: what run_full_pipeline would deploy."""
        return self.reviewer_passed and self.tests_passed


def _check(code: str, requirements: str, reviewer: ReviewerAgent, disputes=None) -> Review:
    """Syntax first (free and certain), then the reviewer. Same as plugin_server._check."""
    error = syntax_error(code)
    if error:
        logger.info(f"Syntax check failed: {error}")
        return Review(passed=False, issues=[f"The code does not parse: {error}"])
    if disputes:
        return reviewer.review(code, requirements, disputes=disputes)
    return reviewer.review(code, requirements)


def run_pipeline(
    prompt: str,
    explain: bool = False,
    max_attempts: int = MAX_ATTEMPTS,
    allow_disputes: bool = False,
) -> PipelineResult:
    """Generate code for prompt, check and debug it, and return what happened.

    With allow_disputes, the Debugger may push back on findings it can show are
    wrong (DebuggerAgent.fix_or_dispute). Its disputes go to the Reviewer and the
    Tester in later rounds, which re-check them. A dispute never passes code on
    its own: the review and the tests must still pass. Off by default, so the loop
    matches run_full_pipeline exactly."""
    coder, reviewer, tester, debugger = CoderAgent(), ReviewerAgent(), TesterAgent(), DebuggerAgent()

    current_code = coder.generate_response(prompt)
    verdicts: list[bool] = []
    debug_rounds = 0
    disputes: list[Dispute] = []

    def debug(feedback: str) -> str:
        if not allow_disputes:
            return debugger.fix(current_code, feedback, prompt)
        result = debugger.fix_or_dispute(current_code, feedback, prompt)
        disputes.extend(result.disputes)
        return result.code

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
            disputes=list(disputes),
        )

    for attempt in range(1, max_attempts + 1):
        review = _check(current_code, prompt, reviewer, disputes)
        verdicts.append(review.passed)

        if review.passed:
            if disputes:
                test_code = tester.write_tests(current_code, prompt, disputes=disputes)
            else:
                test_code = tester.write_tests(current_code, prompt)
            test_result = run_tests(current_code, test_code)
            if test_result.passed:
                return result(attempt, review, True, f"Passed review and tests on attempt {attempt}.")
            if attempt == max_attempts:
                return result(
                    attempt, review, False,
                    f"Halted after {max_attempts} attempts: the last one passed review but failed tests.",
                )
            current_code = debug(test_result.as_text())
            debug_rounds += 1
            continue

        if attempt == max_attempts:
            return result(attempt, review, False, f"Halted after {max_attempts} failed checks.")
        current_code = debug(review.as_text())
        debug_rounds += 1

    raise ValueError("max_attempts must be at least 1")

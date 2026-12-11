"""
Optional W&B Weave tracing.

Tracing turns on only when both are true:
  1. the `weave` package is installed (pip install "codeagent-mcp[tracing]")
  2. WANDB_API_KEY is set

Otherwise `trace_agent_call` returns the method's result unchanged, so existing
users and the test suite never import weave or make a network call.

weave.init() runs lazily, on the first traced call rather than at import, so
importing CodeAgent never contacts W&B. Once initialised, Weave also patches
the Anthropic SDK, so each agent call gets a child trace with the raw API
request, token usage and latency.
"""
import functools
import importlib
import importlib.util
import logging
import os
import re
from typing import Any, Callable

WEAVE_PROJECT = "codeagent"

logger = logging.getLogger("Tracing")

_weave: Any = None          # the weave module once initialised, else None
_init_attempted = False     # init runs at most once per process
_ops: dict[str, Any] = {}   # one weave op per agent role, reused across calls


def tracing_enabled() -> bool:
    """True if weave is installed and WANDB_API_KEY is set. Does not initialise anything."""
    if not os.getenv("WANDB_API_KEY"):
        return False
    return importlib.util.find_spec("weave") is not None


def get_weave():
    """The initialised weave module, or None when tracing is off. Calls weave.init once."""
    global _weave, _init_attempted
    if _init_attempted:
        return _weave
    if not tracing_enabled():
        # Not marked as attempted: a key set later in the process still turns tracing on
        return None
    _init_attempted = True
    try:
        weave = importlib.import_module("weave")
        weave.init(WEAVE_PROJECT)
        _weave = weave
    except Exception as e:  # tracing must never break the pipeline
        logger.warning(f"Weave tracing disabled: weave.init failed ({e})")
        _weave = None
    return _weave


def reset_tracing() -> None:
    """Forget any initialised state. For tests."""
    global _weave, _init_attempted
    _weave = None
    _init_attempted = False
    _ops.clear()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "agent"


def op_name(agent: Any) -> str:
    """The trace name for an agent call, e.g. 'ReviewerAgent.code_reviewer'."""
    return f"{type(agent).__name__}.{_slug(getattr(agent, 'role', ''))}"


def _drop_self(inputs: dict) -> dict:
    # The agent object holds the API client: log the prompt, not the client
    return {k: v for k, v in inputs.items() if k != "self"}


def trace_agent_call(method: Callable) -> Callable:
    """Decorate an agent method so each call is a Weave trace named after the
    agent's class and role. A plain pass-through when tracing is off."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        weave = get_weave()
        if weave is None:
            return method(self, *args, **kwargs)

        name = op_name(self)
        op = _ops.get(name)
        if op is None:
            op = weave.op(method, name=name, postprocess_inputs=_drop_self)
            _ops[name] = op
        attributes = {
            "agent": type(self).__name__,
            "role": getattr(self, "role", ""),
            "model": getattr(self, "_model_name", ""),
        }
        with weave.attributes(attributes):
            return op(self, *args, **kwargs)

    return wrapper

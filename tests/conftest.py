import pytest


@pytest.fixture(autouse=True)
def no_real_tracing(monkeypatch):
    """base.py loads .env, which may hold a real WANDB_API_KEY. Unit tests must
    never send traces, so every test starts with tracing off and a clean state.
    Tests that need tracing on set a key and a fake weave module themselves."""
    # Imported here, not at the top: importing the package loads .env, and the
    # test modules must set their placeholder ANTHROPIC_API_KEY first, or the
    # live tests in test_live_requirements.py stop skipping.
    from codeagent_mcp import tracing

    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    tracing.reset_tracing()
    yield
    tracing.reset_tracing()

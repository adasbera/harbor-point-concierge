from collections.abc import Iterator

import pytest

from concierge import config


@pytest.fixture
def fake_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fake settings so tests never read real keys or reach a real endpoint."""
    values = {
        "WANDB_API_KEY": "test-key",
        "WANDB_ENTITY": "test-entity",
        "WANDB_EVAL_PROJECT": "test-project",
        "INFERENCE_BASE_URL": "http://inference.test/v1",
        "TRAINED_MODEL_BASE_URL": "http://trained.test/v1",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    # .env may set it on the real machine; tests opt in per case.
    monkeypatch.delenv("LOCAL_BASE_URL", raising=False)
    config._client.cache_clear()
    yield
    config._client.cache_clear()

import pytest

from concierge import config


def test_base_url_routes_trained_models(fake_env: None) -> None:
    assert config.base_url_for("wandb-artifact:///team/proj/student:v3") == "http://trained.test/v1"
    assert config.base_url_for("llama3.1:8b") == "http://inference.test/v1"


def test_local_base_url_takes_ids_without_org(fake_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_BASE_URL", "http://localhost.test/v1")
    assert config.base_url_for("qwen3.8") == "http://localhost.test/v1"
    assert config.base_url_for("nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B") == "http://inference.test/v1"
    assert config.base_url_for("wandb-artifact:///team/proj/student:v3") == "http://trained.test/v1"


def test_eval_project(fake_env: None) -> None:
    assert config.eval_project() == "test-entity/test-project"


def test_one_client_per_base_url(fake_env: None) -> None:
    first = config._client("http://inference.test/v1")
    assert config._client("http://inference.test/v1") is first
    assert config._client("http://trained.test/v1") is not first


def test_client_routes_by_model(fake_env: None) -> None:
    assert config.client("llama3.1:8b") is config._client("http://inference.test/v1")
    assert config.client("wandb-artifact:///team/proj/student:v3") is config._client("http://trained.test/v1")


def test_missing_setting_names_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SPIKE_MODEL", raising=False)
    with pytest.raises(RuntimeError, match="SPIKE_MODEL"):
        config.require_env("SPIKE_MODEL")


def test_weave_settings_keep_names_visible() -> None:
    assert config.WEAVE_SETTINGS["redact_pii"] is True
    assert "PERSON" not in config.WEAVE_SETTINGS["redact_pii_fields"]
    assert "LOCATION" not in config.WEAVE_SETTINGS["redact_pii_fields"]


def test_sandbox_mode_defaults_to_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SANDBOX_MODE", raising=False)
    assert config.sandbox_mode() == "local"
    monkeypatch.setenv("SANDBOX_MODE", "remote")
    assert config.sandbox_mode() == "remote"
    monkeypatch.setenv("SANDBOX_MODE", "cloud")
    with pytest.raises(RuntimeError, match="SANDBOX_MODE"):
        config.sandbox_mode()


def test_prod_project(fake_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WANDB_PROD_PROJECT", "test-prod")
    assert config.prod_project() == "test-entity/test-prod"


def test_redaction_patch_handles_boxed_strings() -> None:
    from weave.trace.box import box
    from weave.utils import pii_redaction

    config.patch_weave_pii_redaction()
    boxed = {"output": box("Your card 4111 1111 1111 1111 is on file."), "items": [box("towels")]}
    redacted = pii_redaction.redact_pii(boxed)
    assert "4111" not in redacted["output"] and "<CREDIT_CARD>" in redacted["output"]
    assert redacted["items"] == ["towels"]
    config.patch_weave_pii_redaction()  # idempotent
    assert pii_redaction._get_engines() is pii_redaction._get_engines()

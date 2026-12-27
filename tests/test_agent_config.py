"""Verify the internal token policy at the Agent settings entry point."""

import pytest

from agent_service.core import config


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("AGENT_INTERNAL_TOKEN", raising=False)
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


@pytest.mark.parametrize("app_env", [None, "dev", "local", "test", " DEV "])
def test_development_can_use_default_internal_token(monkeypatch, app_env):
    if app_env is not None:
        monkeypatch.setenv("APP_ENV", app_env)

    settings = config.get_settings()

    assert settings.is_dev
    assert settings.agent_internal_token == "dev-internal-token"


@pytest.mark.parametrize("app_env", ["production", "prod", "staging", ""])
@pytest.mark.parametrize("token", [None, "", "  ", "dev-internal-token"])
def test_non_development_requires_non_default_internal_token(monkeypatch, app_env, token):
    monkeypatch.setenv("APP_ENV", app_env)
    if token is not None:
        monkeypatch.setenv("AGENT_INTERNAL_TOKEN", token)

    with pytest.raises(ValueError, match="AGENT_INTERNAL_TOKEN must be set"):
        config.get_settings()


@pytest.mark.parametrize("app_env", ["dev", "production"])
def test_explicit_internal_token_is_preserved(monkeypatch, app_env):
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "configured-test-value")

    assert config.get_settings().agent_internal_token == "configured-test-value"

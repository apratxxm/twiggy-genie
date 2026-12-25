"""Which key each model provider gets from the environment."""

import pytest

from twiggy.genie.settings import GenieSettings

GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"


@pytest.fixture
def env(monkeypatch):
    def put(second_url, second_key=None):
        for number, url, key in ((1, GEMINI, "first-key"), (2, second_url, second_key)):
            monkeypatch.setenv(f"LLM_{number}_BASE_URL", url)
            monkeypatch.setenv(f"LLM_{number}_MODEL", f"model-{number}")
            monkeypatch.delenv(f"LLM_{number}_EXTRA_BODY", raising=False)
            if key is None:
                monkeypatch.delenv(f"LLM_{number}_API_KEY", raising=False)
            else:
                monkeypatch.setenv(f"LLM_{number}_API_KEY", key)
        return [provider.api_key for provider in GenieSettings.from_env().providers]

    return put


@pytest.mark.parametrize("second_url", [GEMINI, GEMINI + "/"])
def test_a_second_model_at_the_same_service_uses_the_first_key(env, second_url):
    assert env(second_url) == ["first-key", "first-key"]


def test_its_own_key_wins(env):
    assert env(GEMINI, "second-key") == ["first-key", "second-key"]


@pytest.mark.parametrize(
    "second_url",
    [
        "https://api.groq.com/openai/v1",
        "http://generativelanguage.googleapis.com/v1beta/openai",
        "https://generativelanguage.googleapis.com.evil.example/v1beta/openai",
        GEMINI + "/other",
    ],
)
def test_the_first_key_is_never_sent_to_another_address(env, second_url):
    assert env(second_url) == ["first-key", ""]

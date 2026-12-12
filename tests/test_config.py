from pathlib import Path

import pytest

from cache_demo.config import ConfigError, load_config

KNOWN_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}


def test_defaults_apply_when_only_the_api_key_is_set():
    config = load_config({"ANTHROPIC_API_KEY": "sk-test"}, KNOWN_MODELS)

    assert config.api_key == "sk-test"
    assert config.model == "claude-opus-5-5"
    assert config.effort == "low"
    assert config.cache_ttl == "5m"
    assert config.chunk_size == 1024
    assert config.iterations == 10
    assert config.reply_limit == "bounded"
    assert config.source_path == Path("alice_in_wonderland.txt")
    assert config.data_dir == Path("data")


def test_every_setting_is_read_from_the_environment():
    config = load_config(
        {
            "ANTHROPIC_API_KEY": "sk-test",
            "CLAUDE_MODEL": "claude-sonnet-5-5",
            "CLAUDE_EFFORT": "high",
            "CACHE_TTL": "miss",
            "CHUNK_SIZE": "4096",
            "ITERATIONS": "3",
            "REPLY_LIMIT": "unbounded",
        },
        KNOWN_MODELS,
    )

    assert config.reply_limit == "unbounded"
    assert config.model == "claude-sonnet-5-5"
    assert config.effort == "high"
    assert config.cache_ttl == "miss"
    assert config.chunk_size == 4096
    assert config.iterations == 3


def test_empty_values_fall_back_to_defaults():
    # A .env line like "CACHE_TTL=" should mean "use the default", not "invalid".
    config = load_config(
        {
            "ANTHROPIC_API_KEY": "sk-test",
            "CLAUDE_MODEL": "",
            "CLAUDE_EFFORT": " ",
            "CACHE_TTL": "",
            "CHUNK_SIZE": "",
            "ITERATIONS": "",
            "REPLY_LIMIT": "",
        },
        KNOWN_MODELS,
    )

    assert config.reply_limit == "bounded"

    assert (config.model, config.effort, config.cache_ttl) == ("claude-opus-5-5", "low", "5m")
    assert (config.chunk_size, config.iterations) == (1024, 10)


def test_cache_ttl_and_effort_are_case_insensitive():
    config = load_config(
        {"ANTHROPIC_API_KEY": "sk-test", "CACHE_TTL": " 1H ", "CLAUDE_EFFORT": "MAX"},
        KNOWN_MODELS,
    )

    assert config.cache_ttl == "1h"
    assert config.effort == "max"


@pytest.mark.parametrize("ttl", ["none", "5m", "1h", "miss"])
def test_each_cache_mode_is_accepted(ttl):
    config = load_config({"ANTHROPIC_API_KEY": "sk-test", "CACHE_TTL": ttl}, KNOWN_MODELS)

    assert config.cache_ttl == ttl


def test_missing_api_key_is_rejected():
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        load_config({}, KNOWN_MODELS)


def test_blank_api_key_is_rejected():
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        load_config({"ANTHROPIC_API_KEY": "   "}, KNOWN_MODELS)


def test_the_missing_key_message_says_a_shell_variable_wins_over_dotenv():
    # `uv run --env-file .env` never overrides a variable the shell already sets, even to "".
    with pytest.raises(ConfigError, match="even an empty one, takes precedence over .env"):
        load_config({"ANTHROPIC_API_KEY": ""}, KNOWN_MODELS)


def test_model_without_a_price_row_is_rejected_and_known_models_are_listed():
    with pytest.raises(ConfigError) as excinfo:
        load_config({"ANTHROPIC_API_KEY": "sk-test", "CLAUDE_MODEL": "gpt-4o"}, KNOWN_MODELS)

    message = str(excinfo.value)
    assert "CLAUDE_MODEL" in message
    assert "gpt-4o" in message
    assert "claude-opus-5-5" in message and "claude-sonnet-5-5" in message


def test_unsupported_effort_is_rejected():
    with pytest.raises(ConfigError, match="CLAUDE_EFFORT"):
        load_config({"ANTHROPIC_API_KEY": "sk-test", "CLAUDE_EFFORT": "extreme"}, KNOWN_MODELS)


def test_unsupported_cache_ttl_is_rejected():
    with pytest.raises(ConfigError, match="CACHE_TTL"):
        load_config({"ANTHROPIC_API_KEY": "sk-test", "CACHE_TTL": "10m"}, KNOWN_MODELS)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CHUNK_SIZE", "0"),
        ("CHUNK_SIZE", "-5"),
        ("CHUNK_SIZE", "abc"),
        ("ITERATIONS", "0"),
        ("ITERATIONS", "1.5"),
    ],
)
def test_chunk_size_and_iterations_must_be_positive_whole_numbers(name, value):
    with pytest.raises(ConfigError, match=name):
        load_config({"ANTHROPIC_API_KEY": "sk-test", name: value}, KNOWN_MODELS)


def test_all_problems_are_reported_in_one_error():
    with pytest.raises(ConfigError) as excinfo:
        load_config(
            {"CLAUDE_EFFORT": "extreme", "CACHE_TTL": "10m", "CHUNK_SIZE": "0"},
            KNOWN_MODELS,
        )

    message = str(excinfo.value)
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_EFFORT", "CACHE_TTL", "CHUNK_SIZE"):
        assert name in message


def test_api_key_never_appears_in_the_config_repr():
    config = load_config({"ANTHROPIC_API_KEY": "sk-ant-secret-value"}, KNOWN_MODELS)

    assert "sk-ant-secret-value" not in repr(config)


def test_reply_limit_is_case_insensitive():
    config = load_config({"ANTHROPIC_API_KEY": "sk-test", "REPLY_LIMIT": "Unbounded"}, KNOWN_MODELS)

    assert config.reply_limit == "unbounded"


def test_unsupported_reply_limit_is_rejected():
    with pytest.raises(ConfigError) as error:
        load_config({"ANTHROPIC_API_KEY": "sk-test", "REPLY_LIMIT": "huge"}, KNOWN_MODELS)

    assert str(error.value) == "REPLY_LIMIT='huge' must be one of: bounded, unbounded."

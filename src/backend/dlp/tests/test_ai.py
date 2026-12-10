"""Tests for the AI recognition of sensitive information types."""
# pylint: disable=redefined-outer-name

from django.core.exceptions import ValidationError

import pytest

from dlp.ai import ai_connection, build_prompt, recognize
from dlp.detection import find_sensitive_data
from dlp.models import DlpSettings, SensitiveInfoType

pytestmark = pytest.mark.django_db


@pytest.fixture
def ai_types():
    """Two types the AI can recognize."""
    return [
        SensitiveInfoType(name="Medical", ai_description="Health of a person."),
        SensitiveInfoType(name="Youth care", ai_description="Child protection."),
    ]


def test_recognize(dlp_settings, ai_types, ai_answer):
    """The types whose numbers the AI answers are recognized."""
    with ai_answer("Here you go: [2]") as client:
        recognition = recognize(dlp_settings, ai_types, "Melding Veilig Thuis")

    assert recognition.info_types == [ai_types[1]]
    assert recognition.model == "small-model"
    assert recognition.response == "Here you go: [2]"
    assert recognition.latency_ms is not None
    assert not recognition.error
    client.assert_called_once_with(
        base_url="https://ai.example.org/v1",
        api_key="secret",
        timeout=10,
        max_retries=0,
    )
    prompt = client.return_value.chat.completions.create.call_args.kwargs["messages"][
        0
    ]["content"]
    assert prompt == recognition.prompt
    assert "1. Medical: Health of a person.\n2. Youth care: Child protection." in prompt
    assert "Melding Veilig Thuis" in prompt


def test_recognize_cached(dlp_settings, ai_types, ai_answer):
    """The same draft is not sent to the AI twice."""
    with ai_answer("[1]") as client:
        recognize(dlp_settings, ai_types, "Diagnose")
        recognition = recognize(dlp_settings, ai_types, "Diagnose")

    client.return_value.chat.completions.create.assert_called_once()
    assert recognition.info_types == [ai_types[0]]
    assert recognition.response == "[1]"
    assert recognition.latency_ms is None


@pytest.mark.parametrize("content", ["I cannot tell.", "", None, "[1, ]"])
def test_recognize_no_answer(dlp_settings, ai_types, ai_answer, content):
    """An answer without an array of numbers recognizes nothing, a malformed
    one what it holds."""
    with ai_answer(content):
        recognition = recognize(dlp_settings, ai_types, "Hello")

    assert recognition.info_types == ([ai_types[0]] if content == "[1, ]" else [])


def test_recognize_failure(dlp_settings, ai_types, ai_answer):
    """A failing or late AI recognizes nothing, and says why."""
    with ai_answer("[1]") as client:
        client.return_value.chat.completions.create.side_effect = TimeoutError(
            "too slow"
        )
        recognition = recognize(dlp_settings, ai_types, "Hello")

    assert recognition.info_types == []
    assert recognition.error == "TimeoutError: too slow"
    assert recognition.latency_ms is not None


def test_recognize_disabled(dlp_settings, ai_types, ai_answer):
    """Nothing is sent to the AI when it is disabled."""
    dlp_settings.ai_enabled = False

    with ai_answer("[1]") as client:
        recognition = recognize(dlp_settings, ai_types, "Diagnose")

    client.assert_not_called()
    assert recognition.info_types == []
    assert not recognition.prompt


def test_ai_connection_falls_back_to_settings(settings):
    """Empty connection fields use the AI_* settings."""
    settings.AI_BASE_URL = "https://env.example.org/v1"
    settings.AI_MODEL = "env-model"
    settings.AI_API_KEY = "env-secret"
    dlp_settings = DlpSettings(ai_model="admin-model")

    assert ai_connection(dlp_settings) == (
        "https://env.example.org/v1",
        "admin-model",
        "env-secret",
    )


def test_ai_connection_incomplete(settings):
    """Without a complete connection there is no AI."""
    settings.AI_API_KEY = None

    assert ai_connection(DlpSettings(ai_base_url="https://ai.example.org")) is None


def test_build_prompt_placeholders():
    """Braces in the prompt, descriptions and draft are left alone."""
    dlp_settings = DlpSettings(ai_prompt='{"a": 1} {types} / {message}')
    info_type = SensitiveInfoType(name="Medical", ai_description="{message}")

    assert (
        build_prompt(dlp_settings, [info_type], "{types}")
        == '{"a": 1} 1. Medical: {message} / {types}'
    )


def test_prompt_needs_placeholders():
    """The prompt must hold both placeholders."""
    dlp_settings = DlpSettings.load()
    dlp_settings.ai_prompt = "Check {message}"

    with pytest.raises(ValidationError, match=r"must contain \{types\}"):
        dlp_settings.save()


def test_find_sensitive_data_with_ai(dlp_settings, ai_recognizes, make_draft):
    """The AI checks the types its rules did not find, and their results add
    up."""
    message = make_draft("BSN 111222333, diagnose diabetes type 2")

    with ai_recognizes("Medical information") as client:
        result = find_sensitive_data(message)

    assert [info_type["name"] for info_type in result["info_types"]] == [
        "Dutch citizen service number (BSN)",
        "Medical information",
    ]
    prompt = client.return_value.chat.completions.create.call_args.kwargs["messages"][
        0
    ]["content"]
    assert "Dutch citizen service number" not in prompt

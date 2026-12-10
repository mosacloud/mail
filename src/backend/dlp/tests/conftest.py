"""Fixtures for the data loss prevention tests."""
# pylint: disable=redefined-outer-name

import re
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache

import pytest

from core import enums, factories

from dlp.models import DlpSettings


@pytest.fixture(autouse=True)
def clear_cache():
    """Start every test without cached AI answers."""
    cache.clear()


@pytest.fixture
def dlp_settings(db):  # pylint: disable=unused-argument
    """Enable the AI with a complete connection."""
    dlp_settings = DlpSettings.load()
    dlp_settings.ai_enabled = True
    dlp_settings.ai_base_url = "https://ai.example.org/v1"
    dlp_settings.ai_model = "small-model"
    dlp_settings.ai_api_key = "secret"
    dlp_settings.save()
    return dlp_settings


@pytest.fixture
def ai_answer():
    """Patch the AI client to answer with the given content."""

    def answer(content):
        client = mock.MagicMock()
        client.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )
        return mock.patch("dlp.ai.OpenAI", client)

    return answer


@pytest.fixture
def ai_recognizes():
    """Patch the AI client to recognize the types of the given names, by their
    number in the prompt."""

    def recognizes(*names):
        def create(**kwargs):
            prompt = kwargs["messages"][0]["content"]
            numbers = [
                match.group(1)
                for name in names
                if (match := re.search(rf"^(\d+)\. {re.escape(name)}:", prompt, re.M))
            ]
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=f"[{', '.join(numbers)}]")
                    )
                ]
            )

        client = mock.MagicMock()
        client.return_value.chat.completions.create.side_effect = create
        return mock.patch("dlp.ai.OpenAI", client)

    return recognizes


@pytest.fixture
def make_draft(db):  # pylint: disable=unused-argument
    """Create a draft holding a text, sent to recipients outside the instance."""

    def make_draft(text, recipients=("huisarts@example.org",)):
        mailbox = factories.MailboxFactory()
        message = factories.MessageFactory(
            is_draft=True,
            is_sender=True,
            subject="Verwijzing",
            sender=factories.ContactFactory(mailbox=mailbox),
            draft_blob=factories.BlobFactory(content=text.encode()),
        )
        for email in recipients:
            factories.MessageRecipientFactory(
                message=message,
                contact=factories.ContactFactory(email=email, mailbox=mailbox),
                type=enums.MessageRecipientTypeChoices.TO,
            )
        return message

    return make_draft

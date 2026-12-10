"""Test checking a draft for sensitive data."""
# pylint: disable=redefined-outer-name

import json
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.urls import reverse

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from core import enums, factories

from dlp.models import DlpLog, DlpSettings

pytestmark = pytest.mark.django_db

BODY = [
    {
        "type": "paragraph",
        "content": [{"type": "text", "text": "Please pay to NL91 ABNA 0417 1643 00"}],
    }
]


@pytest.fixture(autouse=True)
def feature_enabled(settings):
    """Enable the sensitive data detection."""
    settings.FEATURE_SENSITIVE_DATA_DETECTION = True


@pytest.fixture
def draft(thread, mailbox):
    """Create a draft with an external recipient and an IBAN in its body."""
    message = factories.MessageFactory(
        thread=thread,
        is_draft=True,
        is_sender=True,
        sender=factories.ContactFactory(email=str(mailbox), mailbox=mailbox),
        draft_blob=factories.BlobFactory(content=json.dumps(BODY).encode()),
    )
    factories.MessageRecipientFactory(
        message=message,
        contact=factories.ContactFactory(email="partner@example.org", mailbox=mailbox),
        type=enums.MessageRecipientTypeChoices.TO,
    )
    return message


def url(message):
    """Get the sensitive data url of a message."""
    return reverse("messages-sensitive-data", kwargs={"id": message.id})


def test_sensitive_data_found(draft, mailbox_access):
    """The information types found in the draft and its external recipients are
    listed."""
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)

    response = client.post(url(draft))

    assert response.status_code == status.HTTP_200_OK
    assert [
        (info_type["name"], info_type["action"])
        for info_type in response.data["info_types"]
    ] == [("IBAN", "warn")]
    assert response.data["external_recipients"] == ["partner@example.org"]


def test_sensitive_data_feature_disabled(draft, mailbox_access, settings):
    """The endpoint does not exist when the feature is disabled."""
    settings.FEATURE_SENSITIVE_DATA_DETECTION = False
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)

    assert client.post(url(draft)).status_code == status.HTTP_404_NOT_FOUND


def test_sensitive_data_sent_message(message, mailbox_access):
    """Only drafts can be checked."""
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)

    assert client.post(url(message)).status_code == status.HTTP_400_BAD_REQUEST


def test_sensitive_data_no_access(draft, other_user):
    """A user without access to the draft cannot check it."""
    client = APIClient()
    client.force_authenticate(user=other_user)

    assert client.post(url(draft)).status_code == status.HTTP_404_NOT_FOUND


def test_sensitive_data_anonymous(draft):
    """An anonymous user cannot check a draft."""
    assert APIClient().post(url(draft)).status_code == status.HTTP_401_UNAUTHORIZED


@pytest.fixture
def ai_enabled():
    """Enable the AI and the log, with an AI answering that nothing matches."""
    cache.clear()
    dlp_settings = DlpSettings.load()
    dlp_settings.ai_enabled = True
    dlp_settings.ai_base_url = "https://ai.example.org/v1"
    dlp_settings.ai_model = "small-model"
    dlp_settings.ai_api_key = "secret"
    dlp_settings.log_enabled = True
    dlp_settings.save()
    with mock.patch("dlp.ai.OpenAI") as client:
        client.return_value.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="[]"))]
        )
        yield client.return_value.chat.completions.create


def test_sensitive_data_ai_and_log(draft, mailbox_access, ai_enabled):
    """The check also asks the AI, and is logged."""
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)

    response = client.post(url(draft))

    assert response.status_code == status.HTTP_200_OK
    assert [info_type["name"] for info_type in response.data["info_types"]] == ["IBAN"]
    ai_enabled.assert_called_once()
    assert DlpLog.objects.get().message == draft


def test_sensitive_data_post_only(draft, mailbox_access):
    """The check only runs before sending, through POST."""
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)

    assert client.get(url(draft)).status_code == status.HTTP_405_METHOD_NOT_ALLOWED


def decision_url(message):
    """Get the url recording the sender's choice for a message."""
    return reverse("messages-sensitive-data-decision", kwargs={"id": message.id})


@pytest.mark.usefixtures("ai_enabled")
def test_sensitive_data_decision(draft, mailbox_access):
    """The sender's choice in the dialog is recorded in the log."""
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)
    client.post(url(draft))

    response = client.post(decision_url(draft), {"decision": "send_anyway"})

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert DlpLog.objects.get().decision == DlpLog.Decision.SEND_ANYWAY


def test_sensitive_data_decision_without_log(draft, mailbox_access):
    """Without the log, the choice is accepted and not kept."""
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)

    response = client.post(decision_url(draft), {"decision": "edit"})

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not DlpLog.objects.exists()


def test_sensitive_data_decision_unknown(draft, mailbox_access):
    """An unknown choice is refused."""
    client = APIClient()
    client.force_authenticate(user=mailbox_access.user)

    response = client.post(decision_url(draft), {"decision": "block"})

    assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_sensitive_data_decision_no_access(draft, other_user):
    """A user without access to the draft cannot record a choice."""
    client = APIClient()
    client.force_authenticate(user=other_user)

    response = client.post(decision_url(draft), {"decision": "edit"})

    assert response.status_code == status.HTTP_404_NOT_FOUND

"""Tests for the log of the sensitive data checks."""
# pylint: disable=redefined-outer-name

import json
import re
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

import pytest
from rest_framework.test import APIClient

from core import factories

from dlp.detection import find_sensitive_data, record_decision
from dlp.models import DlpLog

pytestmark = pytest.mark.django_db


@pytest.fixture
def log_enabled(dlp_settings):
    """Enable the log, next to the AI."""
    dlp_settings.log_enabled = True
    dlp_settings.save()
    return dlp_settings


def test_log_disabled(dlp_settings, ai_answer, make_draft):
    """Nothing is logged unless the log is enabled."""
    with ai_answer("[]"):
        find_sensitive_data(make_draft("BSN 111222333"))

    assert not DlpLog.objects.exists()


def test_log_check(log_enabled, ai_recognizes, make_draft):
    """The check is logged with what the AI was asked and answered."""
    message = make_draft("BSN 111222333, diagnose diabetes")

    with ai_recognizes("Medical information"):
        find_sensitive_data(message)

    entry = DlpLog.objects.get()
    assert entry.message == message
    assert entry.action == DlpLog.Action.WARN
    assert entry.text == "Verwijzing\nBSN 111222333, diagnose diabetes"
    assert entry.info_types == [
        "Dutch citizen service number (BSN)",
        "Medical information",
    ]
    assert entry.ai_info_types == ["Medical information"]
    assert entry.ai_model == "small-model"
    assert "diagnose diabetes" in entry.ai_prompt
    assert re.fullmatch(r"\[\d+\]", entry.ai_response)
    assert entry.ai_latency_ms is not None


def test_log_last_check_per_draft(log_enabled, ai_answer, make_draft):
    """A draft keeps one entry, updated by every check, its review included."""
    message = make_draft("Hello")
    with ai_answer("[]"):
        find_sensitive_data(message)
    DlpLog.objects.update(assessment=DlpLog.Assessment.CORRECT)

    message.draft_blob = factories.BlobFactory(content=b"BSN 111222333")
    message.save()
    with ai_answer("[]"):
        find_sensitive_data(message)

    entry = DlpLog.objects.get()
    assert entry.action == DlpLog.Action.WARN
    assert entry.assessment == DlpLog.Assessment.CORRECT


def test_log_nothing_found(log_enabled, ai_answer, make_draft):
    """A check that finds nothing is logged too, to spot false negatives."""
    with ai_answer("[]"):
        find_sensitive_data(make_draft("Hello"))

    entry = DlpLog.objects.get()
    assert entry.action == DlpLog.Action.NONE
    assert entry.info_types == []


def test_log_ai_error(log_enabled, ai_answer, make_draft):
    """A failing AI is logged with its error."""
    with ai_answer("[1]") as client:
        client.return_value.chat.completions.create.side_effect = TimeoutError("late")
        find_sensitive_data(make_draft("Hello"))

    assert DlpLog.objects.get().ai_error == "TimeoutError: late"


def test_log_retention(log_enabled, ai_answer, make_draft):
    """Entries older than the retention are deleted."""
    with ai_answer("[]"):
        find_sensitive_data(make_draft("Old"))
    DlpLog.objects.update(updated_at=timezone.now() - timedelta(days=31))

    with ai_answer("[]"):
        find_sensitive_data(make_draft("New"))

    assert [entry.text for entry in DlpLog.objects.all()] == ["Verwijzing\nNew"]


def test_export_jsonl(log_enabled, ai_answer, make_draft):
    """The admin exports the selected entries as JSON lines."""
    with ai_answer("[]"):
        find_sensitive_data(make_draft("Diagnose"))
    entry = DlpLog.objects.get()
    client = APIClient()
    client.force_login(factories.UserFactory(is_superuser=True, is_staff=True))

    response = client.post(
        reverse("admin:dlp_dlplog_changelist"),
        {"action": "export_jsonl", "_selected_action": [entry.id]},
    )

    assert response["Content-Type"] == "application/x-ndjson"
    lines = response.content.decode().splitlines()
    assert len(lines) == 1
    exported = json.loads(lines[0])
    assert exported["text"] == "Verwijzing\nDiagnose"
    assert exported["ai_response"] == "[]"


def test_log_keeps_newer_draft_version(log_enabled, ai_answer, make_draft):
    """A check of an older version of the draft finishing last does not
    overwrite the entry of a newer one."""
    message = make_draft("BSN 111222333")
    with ai_answer("[]"):
        find_sensitive_data(message)
    DlpLog.objects.update(draft_updated_at=message.updated_at + timedelta(seconds=1))

    message.draft_blob = factories.BlobFactory(content=b"Hello")
    with ai_answer("[]"):
        find_sensitive_data(message)

    assert DlpLog.objects.get().text == "Verwijzing\nBSN 111222333"


def test_log_decision(log_enabled, ai_answer, make_draft):
    """The sender's choice in the dialog is kept with the entry, also when the
    edited draft is checked again."""
    message = make_draft("BSN 111222333")
    with ai_answer("[]"):
        find_sensitive_data(message)

    record_decision(message, DlpLog.Decision.EDIT)
    message.draft_blob = factories.BlobFactory(content=b"Hello")
    message.save()
    with ai_answer("[]"):
        find_sensitive_data(message)

    entry = DlpLog.objects.get()
    assert entry.action == DlpLog.Action.NONE
    assert entry.decision == DlpLog.Decision.EDIT

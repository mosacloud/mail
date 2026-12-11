"""Tests for the sensitive information type model."""

import importlib

from django.apps import apps
from django.core.exceptions import ValidationError

import pytest

from dlp.models import (
    DEFAULT_AI_PROMPT,
    DlpSettings,
    SensitiveInfoType,
    validator_choices,
)

pytestmark = pytest.mark.django_db


def test_validator_choices():
    """Every python-stdnum format can be picked as a validator."""
    names = [name for name, _label in validator_choices()]

    assert {"iban", "luhn", "nl.bsn", "fr.nir", "be.nn"} <= set(names)
    assert dict(validator_choices())["nl.bsn"].startswith("nl.bsn: BSN")


def test_save_custom_info_type():
    """A pattern with several validators and hotwords is saved."""
    info_type = SensitiveInfoType.objects.create(
        name="National number",
        pattern=r"\d{9,11}",
        validators=["nl.bsn", "be.nn"],
        hotwords=["bsn", "rijksregisternummer"],
    )

    assert info_type.validators == ["nl.bsn", "be.nn"]


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({}, "Add a pattern, validators or both"),
        ({"validators": ["luhn"]}, "needs a pattern for the format"),
        ({"pattern": r"\d{9}", "keywords": ["bsn"]}, "Not used with Pattern detection"),
        ({"detection": "keywords"}, "Required for this detection"),
        (
            {"detection": "keywords", "keywords": ["bsn"], "validators": ["nl.bsn"]},
            "Not used with Keywords detection",
        ),
        ({"pattern": r"(\d{9}"}, "Invalid regular expression"),
        (
            {"detection": "keywords", "keywords": ["bsn"], "exclusions": ["111222333"]},
            "Not used with Keywords detection",
        ),
        ({"pattern": r"\d{9}", "validators": ["nl.unknown"]}, "not a valid choice"),
        (
            {"detection": "keywords", "keywords": ["bsn"], "ai_description": "A BSN."},
            "Not used with Keywords detection",
        ),
        ({"detection": "ai"}, "Required for this detection"),
        (
            {"detection": "ai", "ai_description": "A BSN.", "keywords": ["bsn"]},
            "Not used with AI classifier detection",
        ),
    ],
)
def test_invalid_info_type(fields, error):
    """A type needs the main field of its detection and none of the fields of
    the other detections, a valid regular expression, known validators and a
    pattern for a checksum algorithm."""
    with pytest.raises(ValidationError, match=error):
        SensitiveInfoType.objects.create(name="Invalid", **fields)


def test_save_ai_classifier():
    """An AI classifier type only has a description."""
    info_type = SensitiveInfoType.objects.create(
        name="Medical", detection="ai", ai_description="Health of a person."
    )

    assert info_type.get_detection_display() == "AI classifier"


@pytest.mark.parametrize(
    ("line_ending", "edited", "per_type"),
    [("\n", False, True), ("\r\n", False, True), ("\n", True, False)],
)
def test_prompt_migration(db, line_ending, edited, per_type):  # pylint: disable=unused-argument
    """The previous default prompt, also as saved in the admin, becomes the
    per-type prompt; an edited prompt is kept."""
    migration = importlib.import_module("dlp.migrations.0012_per_type_answers")
    prompt = migration.PREVIOUS_PROMPT.replace("\n", line_ending)
    if edited:
        prompt += " Be strict."
    dlp_settings = DlpSettings.load()
    dlp_settings.ai_prompt = prompt
    dlp_settings.save()

    migration.answer_per_type(apps, None)

    dlp_settings.refresh_from_db()
    assert dlp_settings.ai_prompt == (DEFAULT_AI_PROMPT if per_type else prompt)

"""Models of the data loss prevention app."""

import re
from functools import cache

from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models

from encrypted_fields.fields import EncryptedTextField
from stdnum.util import get_number_modules

from core.models import BaseModel


@cache
def validator_choices():
    """List the number formats python-stdnum can validate."""
    choices = []
    for module in get_number_modules():
        name = module.__name__.removeprefix("stdnum.")
        description = (module.__doc__ or name).strip().splitlines()[0]
        choices.append((name, f"{name}: {description}"))
    return sorted(choices)


def is_generic_checksum(validator: str) -> bool:
    """Tell whether the validator is a checksum algorithm that does not define
    the format of the number, such as luhn."""
    return validator in ("luhn", "verhoeff", "damm") or validator.startswith("iso7064.")


class Detection(models.TextChoices):
    """How a sensitive information type is found in a draft."""

    PATTERN = "pattern", "Pattern"
    KEYWORDS = "keywords", "Keywords"
    AI = "ai", "AI classifier"


DETECTION_FIELDS = {
    Detection.PATTERN: ("pattern", "validators", "hotwords"),
    Detection.KEYWORDS: ("keywords",),
    Detection.AI: ("ai_description",),
}


class DlpAction(models.TextChoices):
    """What happens when a draft holding a type is sent outside the instance."""

    WARN = "warn", "Warn"


class SensitiveInfoType(BaseModel):
    """A kind of sensitive data the composer warns about when a draft holding
    it goes outside the instance. As in DLP tools, it is found by a pattern
    whose candidates pass a checksum, with a hotword nearby, by a list of
    keywords, or by an AI classifier from its description."""

    name = models.CharField(
        "name",
        max_length=255,
        help_text="Shown to the user when this type is found in a draft.",
    )
    detection = models.CharField(
        "detection",
        max_length=16,
        choices=Detection.choices,
        default=Detection.PATTERN,
    )
    pattern = models.TextField(
        "pattern",
        blank=True,
        help_text="Regular expression finding the candidates, e.g. CL-\\d{6}. "
        "Optional with validators of a format, such as nl.bsn or iban, which "
        "find their candidates in any notation; needed with a checksum "
        "algorithm such as luhn.",
    )
    validators = ArrayField(
        models.CharField(max_length=64, choices=validator_choices),
        verbose_name="validators",
        default=list,
        blank=True,
        help_text="A candidate counts when it passes one of these checksums.",
    )
    hotwords = ArrayField(
        models.CharField(max_length=255),
        verbose_name="hotwords",
        default=list,
        blank=True,
        help_text="Comma-separated. When given, one of them must appear within "
        "300 characters of a candidate, as a whole word regardless of case.",
    )
    keywords = ArrayField(
        models.CharField(max_length=255),
        verbose_name="keywords",
        default=list,
        blank=True,
        help_text="Comma-separated. Any of them is a match, as a whole word "
        "regardless of case.",
    )
    ai_description = models.TextField(
        "description",
        blank=True,
        help_text="What the AI classifier recognizes, e.g. information about "
        "the health of a person. Used when the AI is enabled in the DLP settings.",
    )
    action = models.CharField(
        "action",
        max_length=16,
        choices=DlpAction.choices,
        default=DlpAction.WARN,
        help_text="Warn: the sender confirms before sending the draft.",
    )
    is_active = models.BooleanField("active", default=True)

    class Meta:
        db_table = "messages_dlp_sensitive_info_type"
        verbose_name = "sensitive information type"
        verbose_name_plural = "sensitive information types"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        """Require the main field of the detection, and only its fields."""
        super().clean()
        own_fields = DETECTION_FIELDS[self.detection]
        errors = {
            name: f"Not used with {self.get_detection_display()} detection."
            for fields in DETECTION_FIELDS.values()
            for name in fields
            if name not in own_fields and getattr(self, name)
        }
        if self.detection == Detection.PATTERN:
            if not self.pattern and not self.validators:
                errors["pattern"] = "Add a pattern, validators or both."
            elif not self.pattern and any(map(is_generic_checksum, self.validators)):
                errors["pattern"] = (
                    "A checksum algorithm such as luhn needs a pattern for the format."
                )
        elif not getattr(self, own_fields[0]):
            errors[own_fields[0]] = "Required for this detection."
        if errors:
            raise ValidationError(errors)
        if self.pattern:
            try:
                re.compile(self.pattern)
            except re.error as error:
                raise ValidationError(
                    {"pattern": f"Invalid regular expression: {error}"}
                ) from error


DEFAULT_AI_PROMPT = """You check an email for sensitive data before it is sent \
outside the organization.

Sensitive data types:
{types}

Email:
\"\"\"
{message}
\"\"\"

Answer with a JSON array of the numbers of the types this email contains, \
e.g. [1, 3], or [] when it contains none. Answer with the array only."""


class DlpSettings(BaseModel):
    """The settings of the sensitive data detection, a single row."""

    ai_enabled = models.BooleanField(
        "AI enabled",
        default=False,
        help_text="Send the drafts with recipients outside the instance to the "
        "AI, for the types found by an AI classifier.",
    )
    ai_base_url = models.URLField(
        "AI base URL",
        blank=True,
        help_text="OpenAI-compatible API. Leave empty to use AI_BASE_URL.",
    )
    ai_model = models.CharField(
        "AI model",
        max_length=255,
        blank=True,
        help_text="Leave empty to use AI_MODEL.",
    )
    ai_api_key = EncryptedTextField(
        "AI API key", blank=True, null=True, help_text="Leave empty to use AI_API_KEY."
    )
    ai_timeout = models.PositiveIntegerField(
        "AI timeout",
        default=10,
        help_text="In seconds. The pattern and keyword results are shown "
        "without the AI when it does not answer in time.",
    )
    ai_prompt = models.TextField(
        "AI prompt",
        default=DEFAULT_AI_PROMPT,
        help_text="{types} is replaced by the numbered names and descriptions "
        "of the AI classifier types, {message} by the subject and body of the "
        "draft.",
    )

    class Meta:
        db_table = "messages_dlp_settings"
        verbose_name = "settings"
        verbose_name_plural = "settings"

    def __str__(self):
        return "DLP settings"

    def clean(self):
        """Require both placeholders in the prompt."""
        super().clean()
        missing = [
            placeholder
            for placeholder in ("{types}", "{message}")
            if placeholder not in self.ai_prompt
        ]
        if missing:
            raise ValidationError(
                {"ai_prompt": f"The prompt must contain {' and '.join(missing)}."}
            )

    @classmethod
    def load(cls):
        """Return the settings, with their defaults when none are saved."""
        return cls.objects.first() or cls()

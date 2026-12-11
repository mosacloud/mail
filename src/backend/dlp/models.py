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
    Detection.PATTERN: ("pattern", "validators", "hotwords", "exclusions"),
    Detection.KEYWORDS: ("keywords",),
    Detection.AI: ("ai_description",),
}


class UncheckedReason(models.TextChoices):
    """Why an attachment, or the end of a draft, is not fully checked."""

    UNSUPPORTED = "unsupported", "Unknown file type"
    TOO_LARGE = "too_large", "Too large"
    UNREADABLE = "unreadable", "Cannot be read"
    IMAGES = "images", "Images not read"
    PARTLY = "partly", "Partly checked"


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
    exclusions = ArrayField(
        models.CharField(max_length=255),
        verbose_name="exclusions",
        default=list,
        blank=True,
        help_text="Comma-separated values that never count, such as your "
        "organization's own IBAN, compared without spaces, dots or dashes and "
        "regardless of case.",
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
outside the organization. The email includes the text of its attachments and \
of the images in them.

Sensitive data types:
{types}

Email:
\"\"\"
{message}
\"\"\"

For each type, decide whether the email contains it. Answer with a JSON object \
giving true or false for every type number, e.g. {"1": false, "2": true}, and \
nothing else."""


class DlpSettings(BaseModel):
    """The settings of the sensitive data detection, a single row."""

    ai_enabled = models.BooleanField(
        "AI enabled",
        default=False,
        help_text="Send the drafts with recipients outside the instance to the "
        "AI, for the types found by an AI classifier.",
    )
    ai_images = models.BooleanField(
        "AI reads images",
        default=False,
        help_text="Have the AI read the image attachments and the PDF pages "
        "holding images, so that their text is checked too. The model must "
        "accept images.",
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
    ai_chunk_size = models.PositiveIntegerField(
        "chunk size",
        default=20000,
        help_text="In characters. The text of a draft and its attachments is "
        "split in chunks of this size, which the AI checks in parallel.",
    )
    ai_chunk_overlap = models.PositiveIntegerField(
        "chunk overlap",
        default=1000,
        help_text="In characters. Each chunk starts with the end of the previous "
        "one, so that no sentence is checked cut in two.",
    )
    ai_max_chunks = models.PositiveIntegerField(
        "maximum chunks",
        default=10,
        help_text="The AI does not check the text after this many chunks.",
    )
    ai_max_images = models.PositiveIntegerField(
        "maximum images",
        default=20,
        help_text="The AI does not read the images after this many.",
    )
    ai_prompt = models.TextField(
        "AI prompt",
        default=DEFAULT_AI_PROMPT,
        help_text="{types} is replaced by the numbered names and descriptions "
        "of the AI classifier types, {message} by the draft and the text of "
        "its attachments. The answer is a JSON object giving true or false for "
        "every type number, or a JSON array of the numbers found.",
    )
    log_enabled = models.BooleanField(
        "log enabled",
        default=False,
        help_text="Keep the last check of every draft, with the prompt and the "
        "answer of the AI, to review and fine-tune the detection. It holds the "
        "text of the drafts, which is personal data.",
    )
    log_retention_days = models.PositiveIntegerField(
        "log retention",
        default=30,
        help_text="In days. Older entries are deleted.",
    )

    class Meta:
        db_table = "messages_dlp_settings"
        verbose_name = "settings"
        verbose_name_plural = "settings"

    def __str__(self):
        return "DLP settings"

    def clean(self):
        """Require both placeholders in the prompt, and chunks longer than
        their overlap."""
        super().clean()
        errors = {}
        missing = [
            placeholder
            for placeholder in ("{types}", "{message}")
            if placeholder not in self.ai_prompt
        ]
        if missing:
            errors["ai_prompt"] = f"The prompt must contain {' and '.join(missing)}."
        if self.ai_chunk_overlap >= self.ai_chunk_size:
            errors["ai_chunk_overlap"] = "The overlap must be smaller than the chunks."
        if errors:
            raise ValidationError(errors)

    @classmethod
    def load(cls):
        """Return the settings, with their defaults when none are saved."""
        return cls.objects.first() or cls()


class DlpLog(BaseModel):
    """The last check of a draft, kept to review and fine-tune the detection."""

    class Action(models.TextChoices):
        """What the detection did."""

        NONE = "none", "Nothing found"
        WARN = "warn", "Warned"

    class Decision(models.TextChoices):
        """What the sender chose in the warning dialog."""

        SEND_ANYWAY = "send_anyway", "Sent anyway"
        EDIT = "edit", "Edited message"

    class Assessment(models.TextChoices):
        """How a reviewer judges the result."""

        CORRECT = "correct", "Correct"
        FALSE_POSITIVE = "false_positive", "False positive"
        FALSE_NEGATIVE = "false_negative", "False negative"

    message = models.ForeignKey(
        "core.Message",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    action = models.CharField("action", max_length=16, choices=Action.choices)
    decision = models.CharField(
        "decision", max_length=16, choices=Decision.choices, blank=True
    )
    unchecked = models.JSONField(
        "not fully checked",
        default=list,
        blank=True,
        help_text="The attachments, or the end of the draft, not fully checked, "
        "with the reason.",
    )
    draft_updated_at = models.DateTimeField("draft version", null=True, blank=True)
    text = models.TextField("text", blank=True)
    info_types = ArrayField(
        models.CharField(max_length=255),
        verbose_name="types found",
        default=list,
        blank=True,
    )
    ai_info_types = ArrayField(
        models.CharField(max_length=255),
        verbose_name="types found by the AI",
        default=list,
        blank=True,
    )
    ai_model = models.CharField("AI model", max_length=255, blank=True)
    ai_prompt = models.TextField("AI prompt", blank=True)
    ai_response = models.TextField("AI response", blank=True)
    ai_error = models.TextField("AI error", blank=True)
    ai_latency_ms = models.PositiveIntegerField(
        "AI latency (ms)", null=True, blank=True
    )
    assessment = models.CharField(
        "assessment", max_length=16, choices=Assessment.choices, blank=True
    )
    notes = models.TextField("notes", blank=True)

    class Meta:
        db_table = "messages_dlp_log"
        verbose_name = "log entry"
        verbose_name_plural = "log"
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.updated_at:%Y-%m-%d %H:%M}: {self.get_action_display()}"

"""Find sensitive data in a draft about to leave the instance."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import cache, lru_cache
from importlib import import_module

from django.utils import timezone

from core.mda.inbound import check_local_recipients
from core.models import Message

from .ai import (
    MAX_PARALLEL_CALLS,
    checked_length,
    reads_images,
    recognize,
    transcribe,
)
from .attachments import read_attachment
from .models import (
    Detection,
    DlpLog,
    DlpSettings,
    SensitiveInfoType,
    UncheckedReason,
)

HOTWORD_PROXIMITY = 300
SEPARATORS = re.compile(r"[\s./-]")
BLANK_LINES = re.compile(r"\n\s*\n")
TOKEN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9./-]*[A-Za-z0-9])?")
GAP = re.compile(r"[ \t\u00a0]+")
MAX_TOKENS = 9
MAX_LENGTH = 40


@cache
def _validator(name: str):
    module = import_module(f"stdnum.{name}")
    compact = getattr(module, "compact", None)

    def is_valid(value: str) -> bool:
        # A validator padding a short number, as nl.bsn does with zeros, would
        # turn any short run of digits into a candidate.
        return module.is_valid(value) and (
            compact is None or len(compact(value)) <= len(value)
        )

    return is_valid


@lru_cache(maxsize=1024)
def _keyword_pattern(keyword: str) -> re.Pattern:
    return re.compile(rf"(?<!\w){re.escape(keyword)}(?!\w)", re.IGNORECASE)


def _has_keyword(keywords, text: str) -> bool:
    return any(_keyword_pattern(keyword).search(text) for keyword in keywords)


def _passing_value(validators, candidate: str) -> str | None:
    """Return the candidate, or its start up to a space, without separators
    when it passes one of the validators: a lenient pattern can run into the
    next word."""
    ends = [len(candidate)] + [
        space.start() for space in reversed(list(re.finditer(r"\s", candidate)))
    ]
    for end in ends:
        value = SEPARATORS.sub("", candidate[:end])
        if any(is_valid(value) for is_valid in validators):
            return value
    return None


def _token_candidates(text: str):
    """Yield the runs of digits and letters starting with a digit, joined up
    to MAX_TOKENS groups apart by spaces, as (start, end, value)."""
    tokens = list(TOKEN.finditer(text))
    for index, first in enumerate(tokens):
        if not any(char.isdigit() for char in first.group()):
            continue
        value = ""
        previous = first
        for token in tokens[index : index + MAX_TOKENS]:
            if token is not first and not GAP.fullmatch(
                text[previous.end() : token.start()]
            ):
                break
            value += SEPARATORS.sub("", token.group())
            if len(value) > MAX_LENGTH:
                break
            previous = token
            yield first.start(), token.end(), value


def _candidates(info_type: SensitiveInfoType, validators, text: str):
    """Yield the candidates of a pattern type that pass its validators, as
    (start, end, value without separators): the matches of its pattern, or the
    tokens of the text when it has none."""
    if info_type.pattern:
        for match in re.finditer(info_type.pattern, text):
            if not validators:
                yield match.start(), match.end(), SEPARATORS.sub("", match.group())
            elif value := _passing_value(validators, match.group()):
                yield match.start(), match.end(), value
        return
    for start, end, value in _token_candidates(text):
        if any(is_valid(value) for is_valid in validators):
            yield start, end, value


def contains_info_type(info_type: SensitiveInfoType, text: str) -> bool:
    """Tell whether the text holds data of the sensitive information type."""
    if info_type.detection == Detection.KEYWORDS:
        return _has_keyword(info_type.keywords, text)

    validators = [_validator(name) for name in info_type.validators]
    excluded = {SEPARATORS.sub("", value).upper() for value in info_type.exclusions}
    for start, end, value in _candidates(info_type, validators, text):
        if value.upper() in excluded:
            continue
        nearby = text[max(0, start - HOTWORD_PROXIMITY) : end + HOTWORD_PROXIMITY]
        if not info_type.hotwords or _has_keyword(info_type.hotwords, nearby):
            return True
    return False


def _blocks_text(node, inline=False) -> str:
    """Flatten the editor blocks of a draft body: inline content on one line,
    blocks on their own lines, and the text of a quoted or forwarded message,
    which leaves with the draft."""
    if isinstance(node, list):
        return ("" if inline else "\n").join(_blocks_text(item) for item in node)
    if isinstance(node, dict):
        if node.get("type") == "quoted-message":
            return str((node.get("props") or {}).get("textBody", ""))
        if isinstance(node.get("text"), str):
            return node["text"]
        return "\n".join(
            _blocks_text(value, inline=key == "content")
            for key, value in node.items()
            if isinstance(value, (list, dict))
        )
    return ""


def read_draft(
    message: Message, dlp_settings: DlpSettings | None = None
) -> tuple[str, list[dict]]:
    """Return the subject, the body text and the text of the attachments of a
    draft, with the images of its attachments as read by the AI when the DLP
    settings let it, and the attachments not fully read with the reason."""
    dlp_settings = dlp_settings or DlpSettings()
    body = (
        message.draft_blob.get_content().decode("utf-8", "replace")
        if message.draft_blob
        else ""
    )
    try:
        blocks = json.loads(body)
    except ValueError:
        blocks = None
    if isinstance(blocks, (list, dict)):
        body = BLANK_LINES.sub("\n\n", _blocks_text(blocks)).strip()

    image_limit = dlp_settings.ai_max_images if reads_images(dlp_settings) else None
    parts, images, unchecked = [], [], []
    for attachment in message.attachments.select_related("blob").order_by("created_at"):
        reading = read_attachment(attachment, image_limit)
        if image_limit is not None:
            image_limit -= len(reading.images)
        if reading.text:
            parts.append(f"\n\nAttachment {attachment.name}:\n{reading.text}")
        images += [(attachment.name, image) for image in reading.images]
        if reading.issue:
            unchecked.append({"name": attachment.name, "reason": reading.issue})
    with ThreadPoolExecutor(MAX_PARALLEL_CALLS) as executor:
        texts = list(
            executor.map(lambda item: transcribe(dlp_settings, item[1]), images)
        )
    parts += [
        f"\n\nImage in {name}:\n{text}"
        for (name, _image), text in zip(images, texts, strict=True)
        if text
    ]
    return f"{message.subject or ''}\n{body}{''.join(parts)}", unchecked


def _log(dlp_settings, message, text, found, unchecked, recognition) -> None:
    """Keep the check as the log entry of the draft, unless a check of a newer
    version of the draft finished first, and drop expired entries."""
    DlpLog.objects.filter(
        updated_at__lt=timezone.now() - timedelta(days=dlp_settings.log_retention_days)
    ).delete()
    if DlpLog.objects.filter(
        message=message, draft_updated_at__gt=message.updated_at
    ).exists():
        return
    DlpLog.objects.update_or_create(
        message=message,
        defaults={
            "draft_updated_at": message.updated_at,
            "action": DlpLog.Action.WARN if found or unchecked else DlpLog.Action.NONE,
            "unchecked": unchecked,
            "text": text,
            "info_types": sorted(info_type.name for info_type in found),
            "ai_info_types": sorted(
                info_type.name for info_type in recognition.info_types
            ),
            "ai_model": recognition.model,
            "ai_prompt": recognition.prompt,
            "ai_response": recognition.response,
            "ai_error": recognition.error,
            "ai_latency_ms": recognition.latency_ms,
        },
    )


def find_sensitive_data(message: Message) -> dict:
    """Return the recipients of a draft outside the instance and, when there
    are any, the active sensitive information types found in it, with the
    action each of them calls for, and what could not be fully checked."""
    recipients = list(
        dict.fromkeys(message.recipients.values_list("contact__email", flat=True))
    )
    local_recipients = check_local_recipients(recipients)
    external_recipients = [
        email for email in recipients if email not in local_recipients
    ]
    if not external_recipients:
        return {"info_types": [], "unchecked": [], "external_recipients": []}

    dlp_settings = DlpSettings.load()
    text, unchecked = read_draft(message, dlp_settings)
    info_types = list(SensitiveInfoType.objects.filter(is_active=True))
    found = [
        info_type
        for info_type in info_types
        if info_type.detection != Detection.AI and contains_info_type(info_type, text)
    ]
    recognition = recognize(
        dlp_settings,
        [info_type for info_type in info_types if info_type.detection == Detection.AI],
        text,
    )
    found += recognition.info_types
    if recognition.prompt and len(text) > checked_length(dlp_settings):
        unchecked.append({"name": "", "reason": UncheckedReason.PARTLY})
    if dlp_settings.log_enabled:
        _log(dlp_settings, message, text, found, unchecked, recognition)
    return {
        "info_types": [
            {"id": info_type.id, "name": info_type.name, "action": info_type.action}
            for info_type in sorted(found, key=lambda info_type: info_type.name)
        ],
        "unchecked": unchecked,
        "external_recipients": external_recipients,
    }


def record_decision(message: Message, decision: str) -> None:
    """Keep what the sender chose in the warning dialog with the log entry of
    the draft, when there is one."""
    DlpLog.objects.filter(message=message).update(decision=decision)

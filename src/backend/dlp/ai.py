"""Recognize sensitive information types, and read images, with an
OpenAI-compatible model."""

import base64
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field

from django.conf import settings
from django.core.cache import cache

from openai import OpenAI

logger = logging.getLogger(__name__)

MAX_TEXT_LENGTH = 20000
CACHE_TIMEOUT = 24 * 60 * 60
PLACEHOLDER = re.compile(r"\{(types|message)\}")
ANSWER = re.compile(r"\[[\d\s,]*\]")
TRANSCRIBE_PROMPT = (
    "Transcribe all the text in this image. Then describe any chart, table, "
    "form or photo in one sentence, with its numbers. Answer with the "
    "transcription and the description only."
)


def ai_connection(dlp_settings):
    """Return the base URL, model and API key, or None when one is missing."""
    connection = (
        dlp_settings.ai_base_url or settings.AI_BASE_URL,
        dlp_settings.ai_model or settings.AI_MODEL,
        dlp_settings.ai_api_key or settings.AI_API_KEY,
    )
    return connection if all(connection) else None


def build_prompt(dlp_settings, info_types, text: str) -> str:
    """Fill the prompt with the numbered AI descriptions and the draft."""
    values = {
        "types": "\n".join(
            f"{number}. {info_type.name}: {info_type.ai_description}"
            for number, info_type in enumerate(info_types, 1)
        ),
        "message": text[:MAX_TEXT_LENGTH],
    }
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], dlp_settings.ai_prompt)


@dataclass
class Recognition:
    """What the AI was asked and answered, and the types it recognized."""

    info_types: list = field(default_factory=list)
    model: str = ""
    prompt: str = ""
    response: str = ""
    error: str = ""
    latency_ms: int | None = None


def recognize(dlp_settings, info_types, text: str) -> Recognition:
    """Ask the AI which information types it recognizes in the text. It
    recognizes none when it is disabled, fails or does not answer in time."""
    connection = ai_connection(dlp_settings)
    if not dlp_settings.ai_enabled or not connection or not info_types:
        return Recognition()

    base_url, model, api_key = connection
    recognition = Recognition(
        model=model, prompt=build_prompt(dlp_settings, info_types, text)
    )
    cache_key = (
        "dlp-ai:"
        + hashlib.sha256(
            json.dumps([base_url, model, recognition.prompt]).encode()
        ).hexdigest()
    )
    recognition.response = cache.get(cache_key)
    if recognition.response is None:
        started = time.monotonic()
        try:
            completion = OpenAI(
                base_url=base_url,
                api_key=api_key,
                timeout=dlp_settings.ai_timeout,
                max_retries=0,
            ).chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": recognition.prompt}],
                temperature=0,
            )
            recognition.response = completion.choices[0].message.content or ""
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.warning("The AI could not check a draft", exc_info=True)
            recognition.response = ""
            recognition.error = f"{type(error).__name__}: {error}"
            return recognition
        finally:
            recognition.latency_ms = round((time.monotonic() - started) * 1000)
        cache.set(cache_key, recognition.response, CACHE_TIMEOUT)

    answer = ANSWER.search(recognition.response)
    numbers = (
        {int(number) for number in re.findall(r"\d+", answer.group())}
        if answer
        else set()
    )
    recognition.info_types = [
        info_type for number, info_type in enumerate(info_types, 1) if number in numbers
    ]
    return recognition


def transcribe(dlp_settings, image: bytes) -> str:
    """Return the text and a description of a JPEG image as read by the AI,
    nothing when reading images is disabled or the AI fails."""
    connection = ai_connection(dlp_settings)
    if not (dlp_settings.ai_enabled and dlp_settings.ai_images and connection):
        return ""

    base_url, model, api_key = connection
    cache_key = "dlp-ai-image:" + hashlib.sha256(model.encode() + image).hexdigest()
    text = cache.get(cache_key)
    if text is None:
        try:
            completion = OpenAI(
                base_url=base_url,
                api_key=api_key,
                timeout=dlp_settings.ai_timeout,
                max_retries=0,
            ).chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": TRANSCRIBE_PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": "data:image/jpeg;base64,"
                                    + base64.b64encode(image).decode()
                                },
                            },
                        ],
                    }
                ],
                temperature=0,
            )
            text = completion.choices[0].message.content or ""
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("The AI could not read an image", exc_info=True)
            return ""
        cache.set(cache_key, text, CACHE_TIMEOUT)
    return text

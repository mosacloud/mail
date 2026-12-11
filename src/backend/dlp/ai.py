"""Recognize sensitive information types, and read images, with an
OpenAI-compatible model."""

import base64
import hashlib
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from django.conf import settings
from django.core.cache import cache

from openai import OpenAI

logger = logging.getLogger(__name__)

MAX_PARALLEL_CALLS = 4
CACHE_TIMEOUT = 24 * 60 * 60
PLACEHOLDER = re.compile(r"\{(types|message)\}")
OBJECT_ANSWER = re.compile(r"\{[^{}]*\}")
LIST_ANSWER = re.compile(r"\[[\d\s,]*\]")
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
    """Fill the prompt with the numbered AI descriptions and the text."""
    values = {
        "types": "\n".join(
            f"{number}. {info_type.name}: {info_type.ai_description}"
            for number, info_type in enumerate(info_types, 1)
        ),
        "message": text,
    }
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], dlp_settings.ai_prompt)


def chunks(dlp_settings, text: str) -> list[str]:
    """Split the text in chunks of the size of the DLP settings, each one
    starting with the overlap at the end of the previous one, up to the
    maximum number of chunks."""
    step = dlp_settings.ai_chunk_size - dlp_settings.ai_chunk_overlap
    starts = range(0, max(len(text), 1), step)
    return [
        text[start : start + dlp_settings.ai_chunk_size]
        for start in starts[: dlp_settings.ai_max_chunks]
    ]


def _content(completion) -> str:
    """Return the text of an answer, without the thinking of a reasoning
    model, which answers in blocks."""
    content = completion.choices[0].message.content or ""
    if isinstance(content, str):
        return content
    return "".join(
        block.get("text", "") for block in content if block.get("type") == "text"
    )


def answered_numbers(response: str) -> set[int]:
    """Return the type numbers the AI answered: the keys set to true in a JSON
    object, or the numbers in a JSON array."""
    if answer := OBJECT_ANSWER.search(response):
        try:
            return {
                int(number)
                for number, found in json.loads(answer.group()).items()
                if found is True
            }
        except ValueError:
            pass
    if answer := LIST_ANSWER.search(response):
        return {int(number) for number in re.findall(r"\d+", answer.group())}
    return set()


@dataclass
class Recognition:
    """What the AI was asked and answered, and the types it recognized."""

    info_types: list = field(default_factory=list)
    model: str = ""
    prompt: str = ""
    response: str = ""
    error: str = ""
    latency_ms: int | None = None


def _ask(dlp_settings, connection, prompt: str) -> tuple[str, str, bool]:
    """Return the answer of the AI to the prompt, the error when it fails, and
    whether the answer came from the cache."""
    base_url, model, api_key = connection
    cache_key = (
        "dlp-ai:"
        + hashlib.sha256(json.dumps([base_url, model, prompt]).encode()).hexdigest()
    )
    response = cache.get(cache_key)
    if response is not None:
        return response, "", True
    try:
        completion = OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=dlp_settings.ai_timeout,
            max_retries=0,
        ).chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        logger.warning("The AI could not check a draft", exc_info=True)
        return "", f"{type(error).__name__}: {error}", False
    response = _content(completion)
    cache.set(cache_key, response, CACHE_TIMEOUT)
    return response, "", False


def recognize(dlp_settings, info_types, text: str) -> Recognition:
    """Ask the AI which information types it recognizes in the chunks of the
    text, in parallel. It recognizes none when it is disabled, and a chunk
    adds none when the AI fails or does not answer in time."""
    connection = ai_connection(dlp_settings)
    if not dlp_settings.ai_enabled or not connection or not info_types:
        return Recognition()

    prompts = [
        build_prompt(dlp_settings, info_types, chunk)
        for chunk in chunks(dlp_settings, text)
    ]
    started = time.monotonic()
    with ThreadPoolExecutor(MAX_PARALLEL_CALLS) as executor:
        answers = list(
            executor.map(lambda prompt: _ask(dlp_settings, connection, prompt), prompts)
        )
    numbers = set()
    for response, _error, _cached in answers:
        numbers |= answered_numbers(response)
    return Recognition(
        info_types=[
            info_type
            for number, info_type in enumerate(info_types, 1)
            if number in numbers
        ],
        model=connection[1],
        prompt="\n\n".join(prompts),
        response="\n".join(response for response, _error, _cached in answers),
        error="\n".join(error for _response, error, _cached in answers if error),
        latency_ms=None
        if all(cached for _response, _error, cached in answers)
        else round((time.monotonic() - started) * 1000),
    )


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
            text = _content(completion)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.warning("The AI could not read an image", exc_info=True)
            return ""
        cache.set(cache_key, text, CACHE_TIMEOUT)
    return text


def reads_images(dlp_settings) -> bool:
    """Tell whether the AI reads the images in attachments."""
    return bool(
        dlp_settings.ai_enabled
        and dlp_settings.ai_images
        and ai_connection(dlp_settings)
    )


def checked_length(dlp_settings) -> int:
    """Return how many characters of a draft the chunks checked by the AI
    cover."""
    step = dlp_settings.ai_chunk_size - dlp_settings.ai_chunk_overlap
    return dlp_settings.ai_chunk_size + (dlp_settings.ai_max_chunks - 1) * step

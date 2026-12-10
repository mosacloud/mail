"""Tests for the attachments, and the end of drafts, not fully checked."""

import io

import pytest
from pypdf import PdfWriter

from core import factories

from dlp import attachments
from dlp.attachments import read_attachment
from dlp.detection import find_sensitive_data, read_draft
from dlp.models import DlpLog
from dlp.tests.test_vision import make_image, make_image_pdf

pytestmark = pytest.mark.django_db


def make_blank_pdf(pages=1, password=None):
    """Build a PDF of blank pages, protected by the password when given."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    if password:
        writer.encrypt(password)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def attach(message, name, content, content_type):
    """Attach a file to the draft."""
    return factories.AttachmentFactory(
        message=message,
        mailbox=message.sender.mailbox,
        name=name,
        blob=factories.BlobFactory(content=content, content_type=content_type),
    )


def reason(name, content, content_type, image_limit=None):
    """Return why the attachment is not fully read."""
    attachment = factories.AttachmentFactory(
        name=name,
        blob=factories.BlobFactory(content=content, content_type=content_type),
    )
    return read_attachment(attachment, image_limit).issue


def test_too_large(monkeypatch):
    """A file over the size limit is not read."""
    monkeypatch.setattr(attachments, "MAX_ATTACHMENT_SIZE", 10)

    assert reason("notes.txt", b"BSN 111222333", "text/plain") == "too_large"


def test_protected_pdf():
    """A PDF protected by a password cannot be read."""
    pdf = make_blank_pdf(password="secret")

    assert reason("secret.pdf", pdf, "application/pdf") == "unreadable"


def test_images_not_read():
    """Images, alone or in a PDF, are not read without the AI reading them."""
    assert reason("scan.png", make_image(), "image/png") == "images"
    assert reason("scan.pdf", make_image_pdf(), "application/pdf") == "images"
    assert reason("scan.pdf", make_image_pdf(), "application/pdf", 5) == ""


def test_pdf_pages_over_limit(monkeypatch):
    """A PDF longer than the page limit is partly read."""
    monkeypatch.setattr(attachments, "MAX_PDF_PAGES", 1)

    assert reason("long.pdf", make_blank_pdf(pages=2), "application/pdf") == "partly"


def test_images_over_limit(dlp_settings, ai_answer, make_draft):
    """The images after the maximum of the DLP settings leave their files
    partly read."""
    dlp_settings.ai_images = True
    dlp_settings.ai_max_images = 1
    dlp_settings.save()
    message = make_draft("Zie bijlagen")
    attach(message, "first.png", make_image(size=(10, 10)), "image/png")
    attach(message, "second.png", make_image(size=(20, 20)), "image/png")

    with ai_answer("text"):
        _text, unchecked = read_draft(message, dlp_settings)

    assert unchecked == [{"name": "second.png", "reason": "partly"}]


def test_end_of_draft_over_chunks(dlp_settings, ai_answer, make_draft):
    """The text after the maximum chunks is reported as the end of the draft."""
    dlp_settings.ai_chunk_size = 100
    dlp_settings.ai_chunk_overlap = 0
    dlp_settings.ai_max_chunks = 1
    dlp_settings.save()

    with ai_answer("[]"):
        result = find_sensitive_data(make_draft("x" * 300))

    assert result["unchecked"] == [{"name": "", "reason": "partly"}]


def test_unchecked_logged(dlp_settings, ai_answer, make_draft):
    """A draft with an attachment not checked warns, and is logged so."""
    dlp_settings.log_enabled = True
    dlp_settings.save()
    message = make_draft("Zie bijlage")
    attach(message, "dossier.zip", b"PK", "application/zip")

    with ai_answer("[]"):
        result = find_sensitive_data(message)

    assert result["info_types"] == []
    assert result["unchecked"] == [{"name": "dossier.zip", "reason": "unsupported"}]
    entry = DlpLog.objects.get()
    assert entry.action == DlpLog.Action.WARN
    assert entry.unchecked == [{"name": "dossier.zip", "reason": "unsupported"}]

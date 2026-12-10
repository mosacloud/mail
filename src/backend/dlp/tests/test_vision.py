"""Tests for the reading of attachment images by the AI."""

import io

import pytest
from PIL import Image

from core import factories

from dlp.attachments import read_attachment
from dlp.detection import read_draft
from dlp.tests.test_attachments import make_pdf

pytestmark = pytest.mark.django_db


def make_image(image_format="PNG", size=(40, 20)):
    """Build an image file."""
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, image_format)
    return buffer.getvalue()


def make_image_pdf(pages=1):
    """Build a PDF whose pages each hold an image."""
    images = [Image.new("RGB", (200, 100), "white") for _ in range(pages)]
    buffer = io.BytesIO()
    images[0].save(buffer, "PDF", save_all=True, append_images=images[1:])
    return buffer.getvalue()


def make_attachment(name, content, content_type, message=None):
    """Create a draft attachment holding the content."""
    extra = {"message": message, "mailbox": message.sender.mailbox} if message else {}
    return factories.AttachmentFactory(
        name=name,
        blob=factories.BlobFactory(content=content, content_type=content_type),
        **extra,
    )


@pytest.fixture
def images_enabled(dlp_settings):
    """Let the AI read images."""
    dlp_settings.ai_images = True
    dlp_settings.save()
    return dlp_settings


def test_image_attachment():
    """An image attachment is given as a JPEG image."""
    images = read_attachment(
        make_attachment("scan.png", make_image(), "image/png"), 5
    ).images

    assert len(images) == 1
    assert images[0].startswith(b"\xff\xd8")


def test_large_image_scaled():
    """A large image is scaled down."""
    content = make_image("JPEG", (4000, 3000))

    image = read_attachment(
        make_attachment("photo.jpg", content, "image/jpeg"), 5
    ).images[0]

    assert Image.open(io.BytesIO(image)).size == (1600, 1200)


def test_pdf_pages_with_images():
    """The PDF pages holding images are rendered, up to the limit."""
    pdf = make_image_pdf(pages=7)

    assert (
        len(
            read_attachment(
                make_attachment("scan.pdf", pdf, "application/pdf"), 5
            ).images
        )
        == 5
    )


def test_pdf_text_pages_not_rendered():
    """A PDF page with text only is not rendered: its text layer is read."""
    pdf = make_pdf("BSN 111222333")

    assert (
        read_attachment(make_attachment("letter.pdf", pdf, "application/pdf"), 5).images
        == []
    )


@pytest.mark.parametrize(
    ("name", "content_type", "content"),
    [("broken.png", "image/png", b"not an image"), ("notes.txt", "text/plain", b"x")],
)
def test_no_images(name, content_type, content):
    """Other files and files that cannot be read give no images."""
    assert read_attachment(make_attachment(name, content, content_type), 5).images == []


def test_draft_text_reads_images(images_enabled, ai_answer, make_draft):
    """The AI reads the images, and its transcript joins the text."""
    message = make_draft("Zie bijlage")
    make_attachment("uitslag.png", make_image(), "image/png", message)

    with ai_answer("85 Low Average IQ Score") as client:
        text = read_draft(message, images_enabled)[0]

    assert "Image in uitslag.png:\n85 Low Average IQ Score" in text
    content = client.return_value.chat.completions.create.call_args.kwargs["messages"][
        0
    ]["content"]
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_draft_text_images_cached(images_enabled, ai_answer, make_draft):
    """The same image is read once."""
    message = make_draft("Zie bijlage")
    make_attachment("uitslag.png", make_image(), "image/png", message)

    with ai_answer("85") as client:
        read_draft(message, images_enabled)[0]
        read_draft(message, images_enabled)[0]

    client.return_value.chat.completions.create.assert_called_once()


def test_draft_text_images_limited(images_enabled, ai_answer, make_draft):
    """No more images than the maximum of the DLP settings are read."""
    images_enabled.ai_max_images = 2
    images_enabled.save()
    message = make_draft("Zie bijlage")
    for size in ((10, 10), (20, 20), (30, 30)):
        make_attachment(f"{size[0]}.png", make_image(size=size), "image/png", message)

    with ai_answer("text") as client:
        read_draft(message, images_enabled)[0]

    assert client.return_value.chat.completions.create.call_count == 2


def test_draft_text_images_disabled(dlp_settings, ai_answer, make_draft):
    """Without the setting, images are not sent to the AI."""
    message = make_draft("Zie bijlage")
    make_attachment("uitslag.png", make_image(), "image/png", message)

    with ai_answer("85") as client:
        text = read_draft(message, dlp_settings)[0]

    client.assert_not_called()
    assert "Image in" not in text

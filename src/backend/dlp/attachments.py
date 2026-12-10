"""Extract the text and the images of draft attachments to look for sensitive
data in them."""

import io
import logging
import re
import zipfile
from html.parser import HTMLParser

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from defusedxml import ElementTree
from PIL import Image
from pypdf import PdfReader

from core.models import Attachment

logger = logging.getLogger(__name__)

MAX_ATTACHMENT_SIZE = 20 * 1024 * 1024
MAX_UNCOMPRESSED_SIZE = 50 * 1024 * 1024
MAX_PDF_PAGES = 50
MAX_TEXT_LENGTH = 200_000
MAX_IMAGE_SIDE = 1600
RENDER_SCALE = 2
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")

OFFICE_EXTENSIONS = (
    ".docx",
    ".docm",
    ".xlsx",
    ".xlsm",
    ".pptx",
    ".odt",
    ".ods",
    ".odp",
)
OFFICE_CONTENT_TYPES = (
    "application/vnd.openxmlformats-officedocument.",
    "application/vnd.oasis.opendocument.",
)
OFFICE_PARTS = re.compile(
    r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml"
    r"|xl/(sharedStrings|worksheets/sheet\d+)\.xml"
    r"|ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml"
    r"|content\.xml"
)
# Paragraphs, headings, shared strings and cells of Office and OpenDocument
# files: their runs are joined without spaces, as a word can span runs.
TEXT_BLOCKS = {"p", "h", "si", "c"}


class _HTMLText(HTMLParser):
    """Collect the text of an HTML document, without its scripts and styles."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skipping += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skipping:
            self.skipping -= 1

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


def _plain_text(content: bytes) -> str:
    return content.decode("utf-8", "replace")


def _html_text(content: bytes) -> str:
    parser = _HTMLText()
    parser.feed(content.decode("utf-8", "replace"))
    return " ".join(parser.parts)


def _office_text(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        parts = [
            info for info in archive.infolist() if OFFICE_PARTS.fullmatch(info.filename)
        ]
        if sum(info.file_size for info in parts) > MAX_UNCOMPRESSED_SIZE:
            return ""
        return "\n".join(
            "".join(element.itertext())
            for info in parts
            for element in ElementTree.fromstring(archive.read(info)).iter()
            if element.tag.rpartition("}")[2] in TEXT_BLOCKS
        )


def _pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted and not reader.decrypt(""):
        return ""
    return "\n".join(page.extract_text() or "" for page in reader.pages[:MAX_PDF_PAGES])


def attachment_text(attachment: Attachment) -> str:
    """Return the text of a text, HTML, Office, OpenDocument or PDF
    attachment, nothing for other files or files that cannot be read."""
    blob = attachment.blob
    name = attachment.name.lower()
    content_type = (blob.content_type or "").lower()
    if blob.size > MAX_ATTACHMENT_SIZE:
        return ""
    if content_type == "application/pdf" or name.endswith(".pdf"):
        extract = _pdf_text
    elif name.endswith(OFFICE_EXTENSIONS) or content_type.startswith(
        OFFICE_CONTENT_TYPES
    ):
        extract = _office_text
    elif content_type == "text/html" or name.endswith((".html", ".htm")):
        extract = _html_text
    elif content_type.startswith("text/") or name.endswith((".txt", ".csv")):
        extract = _plain_text
    else:
        return ""
    try:
        return extract(blob.get_content())[:MAX_TEXT_LENGTH]
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("Could not read an attachment of a draft", exc_info=True)
        return ""


def _jpeg(image: Image.Image) -> bytes:
    image = image.convert("RGB")
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


def _pdf_images(content: bytes, limit: int) -> list[bytes]:
    """Render up to `limit` PDF pages holding anything else than text, such as
    images, drawings or patterns."""
    images = []
    for page in pdfium.PdfDocument(content):
        if len(images) == limit:
            break
        if any(
            obj.type != pdfium_raw.FPDF_PAGEOBJ_TEXT
            for obj in page.get_objects(max_depth=2)
        ):
            images.append(_jpeg(page.render(scale=RENDER_SCALE).to_pil()))
    return images


def attachment_images(attachment: Attachment, limit: int) -> list[bytes]:
    """Return an image attachment, or up to `limit` PDF pages holding images,
    as JPEG images for the AI to read, nothing for other files or files that
    cannot be read."""
    blob = attachment.blob
    name = attachment.name.lower()
    content_type = (blob.content_type or "").lower()
    if blob.size > MAX_ATTACHMENT_SIZE:
        return []
    try:
        if content_type == "application/pdf" or name.endswith(".pdf"):
            return _pdf_images(blob.get_content(), limit)
        if content_type.startswith("image/") or name.endswith(IMAGE_EXTENSIONS):
            return [_jpeg(Image.open(io.BytesIO(blob.get_content())))]
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("Could not read the images of an attachment", exc_info=True)
    return []

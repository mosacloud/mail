"""Extract the text and the images of draft attachments to look for sensitive
data in them."""

import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from defusedxml import ElementTree
from PIL import Image
from pypdf import PdfReader

from core.models import Attachment

from .models import UncheckedReason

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


class TooLarge(Exception):
    """An attachment too large to read."""


class Unreadable(Exception):
    """An attachment that cannot be read, such as a protected file."""


@dataclass
class Reading:
    """The text and images read from an attachment, and why it was not fully
    read, if it was not."""

    text: str = ""
    images: list[bytes] = field(default_factory=list)
    issue: str = ""


def _office_text(content: bytes) -> tuple[str, bool]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        parts = [
            info for info in archive.infolist() if OFFICE_PARTS.fullmatch(info.filename)
        ]
        if sum(info.file_size for info in parts) > MAX_UNCOMPRESSED_SIZE:
            raise TooLarge
        return "\n".join(
            "".join(element.itertext())
            for info in parts
            for element in ElementTree.fromstring(archive.read(info)).iter()
            if element.tag.rpartition("}")[2] in TEXT_BLOCKS
        ), True


def _pdf_text(content: bytes) -> tuple[str, bool]:
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted and not reader.decrypt(""):
        raise Unreadable
    return "\n".join(
        page.extract_text() or "" for page in reader.pages[:MAX_PDF_PAGES]
    ), len(reader.pages) <= MAX_PDF_PAGES


def _jpeg(image: Image.Image) -> bytes:
    image = image.convert("RGB")
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


def _pdf_images(content: bytes, limit: int | None) -> tuple[list[bytes], int]:
    """Render up to `limit` PDF pages holding anything else than text, such as
    images, drawings or patterns, and count all those pages."""
    images = []
    count = 0
    for page in pdfium.PdfDocument(content):
        if any(
            obj.type != pdfium_raw.FPDF_PAGEOBJ_TEXT
            for obj in page.get_objects(max_depth=2)
        ):
            count += 1
            if limit is not None and len(images) < limit:
                images.append(_jpeg(page.render(scale=RENDER_SCALE).to_pil()))
    return images, count


def _kind(name: str, content_type: str) -> str:
    if content_type == "application/pdf" or name.endswith(".pdf"):
        return "pdf"
    if name.endswith(OFFICE_EXTENSIONS) or content_type.startswith(
        OFFICE_CONTENT_TYPES
    ):
        return "office"
    if content_type == "text/html" or name.endswith((".html", ".htm")):
        return "html"
    if content_type.startswith("text/") or name.endswith((".txt", ".csv")):
        return "text"
    if content_type.startswith("image/") or name.endswith(IMAGE_EXTENSIONS):
        return "image"
    return ""


def _read(kind: str, content: bytes, image_limit: int | None) -> Reading:
    if kind == "image":
        if image_limit is None:
            return Reading(issue=UncheckedReason.IMAGES)
        if not image_limit:
            return Reading(issue=UncheckedReason.PARTLY)
        return Reading(images=[_jpeg(Image.open(io.BytesIO(content)))])
    if kind == "pdf":
        text, complete = _pdf_text(content)
        images, count = _pdf_images(content, image_limit)
        if count and image_limit is None:
            return Reading(text=text, issue=UncheckedReason.IMAGES)
        complete = complete and count == len(images)
    elif kind == "office":
        text, complete = _office_text(content)
        images = []
    else:
        text = content.decode("utf-8", "replace")
        if kind == "html":
            parser = _HTMLText()
            parser.feed(text)
            text = " ".join(parser.parts)
        complete, images = True, []
    complete = complete and len(text) <= MAX_TEXT_LENGTH
    return Reading(
        text=text[:MAX_TEXT_LENGTH],
        images=images,
        issue="" if complete else UncheckedReason.PARTLY,
    )


def read_attachment(attachment: Attachment, image_limit: int | None) -> Reading:
    """Read the text of an attachment and, up to `image_limit` when the AI
    reads images, its images as JPEG; say why it is not fully read when it is
    not: an unknown type, a size over the limit, a file that cannot be read,
    images that are not read, or a part left over by a limit."""
    blob = attachment.blob
    kind = _kind(attachment.name.lower(), (blob.content_type or "").lower())
    if not kind:
        return Reading(issue=UncheckedReason.UNSUPPORTED)
    if blob.size > MAX_ATTACHMENT_SIZE:
        return Reading(issue=UncheckedReason.TOO_LARGE)
    try:
        return _read(kind, blob.get_content(), image_limit)
    except TooLarge:
        return Reading(issue=UncheckedReason.TOO_LARGE)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("Could not read an attachment of a draft", exc_info=True)
        return Reading(issue=UncheckedReason.UNREADABLE)

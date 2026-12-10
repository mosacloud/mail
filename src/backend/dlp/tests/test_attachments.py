"""Tests for the text extraction of draft attachments."""

import io
import zipfile

import pytest

from core import factories

from dlp import attachments
from dlp.attachments import read_attachment
from dlp.detection import find_sensitive_data, read_draft

pytestmark = pytest.mark.django_db

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
ODF_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ODT_TYPE = "application/vnd.oasis.opendocument.text"


def make_zip(files):
    """Build a zip archive holding the given files."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def make_pdf(text):
    """Build a one-page PDF showing the text."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return pdf


DOCX = make_zip(
    {
        "word/document.xml": (
            f'<w:document xmlns:w="{WORD}"><w:body><w:p>'
            "<w:r><w:t>Burger</w:t></w:r><w:r><w:t>servicenummer: 111</w:t></w:r>"
            "<w:r><w:t>222333</w:t></w:r></w:p></w:body></w:document>"
        )
    }
)
XLSX = make_zip(
    {
        "xl/sharedStrings.xml": f'<sst xmlns="{SHEET}"><si><t>BSN</t></si></sst>',
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{SHEET}"><sheetData><row>'
            '<c t="s"><v>0</v></c><c><v>111222333</v></c>'
            "</row></sheetData></worksheet>"
        ),
    }
)
ODT = make_zip(
    {
        "content.xml": (
            f'<office:document-content xmlns:text="{ODF_TEXT}" '
            'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0">'
            "<text:p>BSN 111222333</text:p></office:document-content>"
        )
    }
)


def make_attachment(name, content, content_type):
    """Create a draft attachment holding the content."""
    return factories.AttachmentFactory(
        name=name,
        blob=factories.BlobFactory(content=content, content_type=content_type),
    )


@pytest.mark.parametrize(
    ("name", "content_type", "content", "expected"),
    [
        ("notes.txt", "text/plain", "BSN 111222333".encode(), "BSN 111222333"),
        ("list.csv", "text/csv", b"name;bsn\nJan;111222333", "Jan;111222333"),
        (
            "page.html",
            "text/html",
            b"<p>BSN <b>111222333</b></p><script>var bsn = 1;</script>",
            "BSN  111222333",
        ),
        ("letter.docx", DOCX_TYPE, DOCX, "Burgerservicenummer: 111222333"),
        ("list.xlsx", XLSX_TYPE, XLSX, "BSN\n0\n111222333"),
        ("letter.odt", ODT_TYPE, ODT, "BSN 111222333"),
        ("letter.pdf", "application/pdf", make_pdf("BSN 111222333"), "BSN 111222333"),
    ],
)
def test_attachment_text(name, content_type, content, expected):
    """Text, HTML, Office, OpenDocument and PDF attachments are read."""
    text = read_attachment(make_attachment(name, content, content_type), None).text

    assert expected in text
    assert "var bsn" not in text


@pytest.mark.parametrize(
    ("name", "content_type", "content", "reason"),
    [
        ("archive.zip", "application/zip", b"PK", "unsupported"),
        ("photo.png", "image/png", b"\x89PNG", "images"),
        ("broken.docx", DOCX_TYPE, b"not a zip", "unreadable"),
        ("broken.pdf", "application/pdf", b"%PDF-1.4 broken", "unreadable"),
    ],
)
def test_attachment_text_unread(name, content_type, content, reason):
    """Other files and files that cannot be read give no text, and say why."""
    reading = read_attachment(make_attachment(name, content, content_type), None)

    assert (reading.text, reading.issue) == ("", reason)


def test_attachment_text_archive_too_large(monkeypatch):
    """An archive unpacking to more than the limit is not read."""
    monkeypatch.setattr(attachments, "MAX_UNCOMPRESSED_SIZE", 10)

    reading = read_attachment(make_attachment("letter.docx", DOCX, DOCX_TYPE), None)

    assert (reading.text, reading.issue) == ("", "too_large")


def test_find_sensitive_data_in_attachment(make_draft):
    """Sensitive data in an attachment is found with the body."""
    message = make_draft("Zie bijlage")
    factories.AttachmentFactory(
        message=message,
        mailbox=message.sender.mailbox,
        name="verwijzing.docx",
        blob=factories.BlobFactory(content=DOCX, content_type=DOCX_TYPE),
    )

    assert "Attachment verwijzing.docx:\nBurgerservicenummer" in read_draft(message)[0]
    assert [
        info_type["name"] for info_type in find_sensitive_data(message)["info_types"]
    ] == ["Dutch citizen service number (BSN)"]

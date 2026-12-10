"""Tests for the sensitive data detection of drafts."""

import json

import pytest

from core import enums, factories

from dlp.detection import contains_info_type, find_sensitive_data, read_draft
from dlp.models import SensitiveInfoType

pytestmark = pytest.mark.django_db

IBAN = "IBAN"
CARD = "Payment card number"
BSN = "Dutch citizen service number (BSN)"
NIR = "French social security number (NIR)"
BE_NN = "Belgian national number"
DE_IDNR = "German tax identification number"
ES_DNI = "Spanish national identity number (DNI)"
IT_CF = "Italian tax code (codice fiscale)"


def contains(name, text):
    """Tell whether the default information type of that name is in the text."""
    return contains_info_type(SensitiveInfoType.objects.get(name=name), text)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (IBAN, "Please pay to NL91ABNA0417164300."),
        (IBAN, "IBAN: NL91 ABNA 0417 1643 00"),
        (IBAN, "DE89 3704 0044 0532 0130 00 TEST"),
        (IBAN, "Rekening NL91 ABNA 0417 1643 00 SENT gisteren"),
        (IBAN, "FR76 3000 6000 0112 3456 7890 189"),
        (IBAN, "NL91.ABNA.0417.1643.00"),
        (IBAN, "iban nl91 abna 0417 164300 graag"),
        (IBAN, "NL91ABNA 04171643 00"),
        (CARD, "Card number 4111 1111 1111 1111"),
        (CARD, "creditcard: 4111-1111-1111-1111"),
        (BSN, "BSN: 111222333"),
        (BSN, "Burgerservicenummer 1234.56.782 van de cliënt"),
        (BSN, "het sofinummer is 123 456 782"),
        (BSN, "Citizen service number\n\n123456782"),
        (NIR, "NIR 184017645108964"),
        (NIR, "2950999126111 77"),
        (NIR, "numéro de sécurité sociale : 2 53 07 2A 073 004 43"),
        (BE_NN, "Rijksregisternummer: 85.07.30-033.28"),
        (DE_IDNR, "Steuer-ID 36 574 261 809"),
        (ES_DNI, "DNI 54362315-K"),
        (IT_CF, "RCCMNL83S18D969H"),
    ],
)
def test_default_info_type_found(name, text):
    """Each default information type finds its valid identifiers."""
    assert contains(name, text)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (IBAN, "NL91ABNA0417164301"),
        (IBAN, "NL91 ABNA 0417"),
        (IBAN, "Dit is ons bankrekeningnummer NL44 44355 33423"),
        (CARD, "Order 4111 1111 1111 1111"),
        (CARD, "card number 4111 1111 1111 1112"),
        (BSN, "Order 123456782 has shipped"),
        (BSN, "BSN: 123456789"),
        (BSN, "BSN: 1234567820"),
        (BSN, "Amount 0.123456782"),
        (BSN, "BSN" + " " * 400 + "123456782"),
        (NIR, "184017645108965"),
        (NIR, "1840176451089641"),
        (BE_NN, "85.07.30-033.28"),
        (BE_NN, "Rijksregisternummer: 85.07.30-033.29"),
        (DE_IDNR, "36 574 261 809"),
        (ES_DNI, "DNI 54362315-A"),
        (IT_CF, "RCCMNL83S18D969A"),
    ],
)
def test_default_info_type_not_found(name, text):
    """A failing checksum, a missing keyword or a longer number is not a match."""
    assert not contains(name, text)


def test_no_false_positives():
    """Ordinary numbers in a mail match none of the default types."""
    text = (
        "Met vriendelijke groet, Gemeente Voorbeeld. Tel. 06-12345678 of "
        "020 123 4567, KvK 12345678, btw NL001234567B01, Postbus 1234, "
        "1000 AB Amsterdam. Factuur 2026-0042 van 10-12-2026, bedrag "
        "€ 1.234,56, zaaknummer Z/26/123456, kenmerk 2026.123.4567."
    )

    assert [
        info_type.name
        for info_type in SensitiveInfoType.objects.all()
        if contains_info_type(info_type, text)
    ] == []


@pytest.mark.parametrize(
    "text", ["Betaal op NL91 ABNA 0417 1643 00", "iban nl91abna0417164300"]
)
def test_exclusions(text):
    """An excluded value never counts, whatever its notation."""
    info_type = SensitiveInfoType.objects.get(name=IBAN)
    info_type.exclusions = ["NL91 ABNA 0417 1643 00"]

    assert not contains_info_type(info_type, text)
    assert contains_info_type(info_type, f"{text} of DE89 3704 0044 0532 0130 00")


def test_exclusions_with_pattern():
    """An excluded value never counts when a pattern finds the candidates."""
    info_type = SensitiveInfoType.objects.get(name=CARD)
    info_type.exclusions = ["4111111111111111"]

    assert not contains_info_type(info_type, "Card number 4111 1111 1111 1111")


def test_keywords_detection():
    """A keywords type matches any of its keywords, as a whole word."""
    info_type = SensitiveInfoType(
        name="Youth care", detection="keywords", keywords=["jeugdzorg"]
    )

    assert contains_info_type(info_type, "Melding JEUGDZORG")
    assert not contains_info_type(info_type, "Jeugdzorgwerker")


def test_any_validator():
    """A candidate counts when it passes any of the validators."""
    info_type = SensitiveInfoType(
        name="National number", pattern=r"\b\d{9,11}\b", validators=["nl.bsn", "be.nn"]
    )

    assert contains_info_type(info_type, "111222333")
    assert contains_info_type(info_type, "85073003328")
    assert not contains_info_type(info_type, "123456789")


@pytest.mark.parametrize(
    "text",
    ["nummer 123456782", "nummer 123 456 782", "nummer 1234.56.782", "nr 12-34-56-782"],
)
def test_validators_without_pattern(text):
    """Without a pattern, the validators find their numbers in any notation."""
    info_type = SensitiveInfoType(name="BSN", validators=["nl.bsn"])

    assert contains_info_type(info_type, text)


def test_validators_without_pattern_no_match():
    """Numbers failing the validators, or split over lines, do not count."""
    info_type = SensitiveInfoType(name="BSN", validators=["nl.bsn"])

    assert not contains_info_type(info_type, "nummer 123 456 789")
    assert not contains_info_type(info_type, "nummer 123\n456 782")


def test_pattern_without_validator():
    """Without validators, every candidate of the pattern counts."""
    info_type = SensitiveInfoType(
        name="Client number", pattern=r"\bCL-\d{6}\b", hotwords=["cliënt"]
    )

    assert contains_info_type(info_type, "Cliënt CL-123456")
    assert not contains_info_type(info_type, "Order CL-123456")


def test_draft_text_flattens_blocks():
    """Inline content stays on one line, blocks and table cells are split,
    without runs of empty lines."""
    body = [
        {
            "type": "paragraph",
            "props": {"textColor": "default"},
            "content": [
                {"type": "text", "text": "BSN ", "styles": {}},
                {"type": "text", "text": "111222333", "styles": {"bold": True}},
            ],
            "children": [
                {"type": "paragraph", "content": [{"type": "text", "text": "child"}]}
            ],
        },
        {
            "type": "table",
            "content": {
                "type": "tableContent",
                "rows": [
                    {
                        "cells": [
                            {
                                "type": "tableCell",
                                "content": [{"type": "text", "text": "a"}],
                            },
                            {
                                "type": "tableCell",
                                "content": [{"type": "text", "text": "b"}],
                            },
                        ]
                    }
                ],
            },
        },
    ]
    message = factories.MessageFactory(
        subject="Subject",
        draft_blob=factories.BlobFactory(content=json.dumps(body).encode()),
    )

    text = read_draft(message)[0]

    assert [line for line in text.split("\n") if line] == [
        "Subject",
        "BSN 111222333",
        "child",
        "a",
        "b",
    ]
    assert "\n\n\n" not in text


def test_draft_text_quoted_message():
    """The text of a quoted or forwarded message is checked, as it leaves
    with the draft."""
    body = [
        {"type": "paragraph", "content": [{"type": "text", "text": "FYI"}]},
        {
            "type": "quoted-message",
            "props": {"mode": "forward", "textBody": "BSN 111222333 of the client"},
            "content": None,
        },
    ]
    message = factories.MessageFactory(
        subject="Fwd: Client",
        draft_blob=factories.BlobFactory(content=json.dumps(body).encode()),
    )

    assert read_draft(message)[0] == "Fwd: Client\nFYI\nBSN 111222333 of the client"


class TestFindSensitiveData:
    """Tests for the detection on a draft and its recipients."""

    @staticmethod
    def draft(text, recipients):
        """Create a draft holding the text, sent to the recipients."""
        mailbox = factories.MailboxFactory()
        message = factories.MessageFactory(
            is_draft=True,
            is_sender=True,
            subject="Hello",
            sender=factories.ContactFactory(mailbox=mailbox),
            draft_blob=factories.BlobFactory(content=text.encode()),
        )
        for email in recipients:
            factories.MessageRecipientFactory(
                message=message,
                contact=factories.ContactFactory(email=email, mailbox=mailbox),
                type=enums.MessageRecipientTypeChoices.TO,
            )
        return message

    def test_found(self):
        """The active information types found are listed with the external
        recipients."""
        message = self.draft(
            "IBAN NL91ABNA0417164300, BSN 111222333", ["huisarts@example.org"]
        )

        result = find_sensitive_data(message)

        assert sorted(
            (info_type["name"], info_type["action"])
            for info_type in result["info_types"]
        ) == [(BSN, "warn"), (IBAN, "warn")]
        assert result["external_recipients"] == ["huisarts@example.org"]

    def test_inactive(self):
        """An inactive information type is not looked for."""
        SensitiveInfoType.objects.update(is_active=False)
        message = self.draft("IBAN NL91ABNA0417164300", ["partner@example.org"])

        assert find_sensitive_data(message)["info_types"] == []

    def test_internal_recipients_only(self):
        """Nothing is looked for when every recipient is on the instance."""
        colleague = factories.MailboxFactory()
        message = self.draft("IBAN NL91ABNA0417164300", [str(colleague)])

        assert find_sensitive_data(message) == {
            "info_types": [],
            "unchecked": [],
            "external_recipients": [],
        }

    def test_external_recipients_only_listed(self):
        """Only the recipients outside the instance are listed."""
        colleague = factories.MailboxFactory()
        message = self.draft(
            "IBAN NL91ABNA0417164300", [str(colleague), "partner@example.org"]
        )

        assert find_sensitive_data(message)["external_recipients"] == [
            "partner@example.org"
        ]

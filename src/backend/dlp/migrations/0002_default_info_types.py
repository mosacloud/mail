from django.db import migrations

NUMBER_START = r"(?<![\w.])"
NUMBER_END = r"(?!\w|[.,]\d)"

DEFAULT_INFO_TYPES = [
    {
        "name": "IBAN",
        "validators": ["iban"],
    },
    {
        "name": "Payment card number",
        "pattern": NUMBER_START + r"\d(?:[ -]?\d){12,18}" + NUMBER_END,
        "validators": ["luhn"],
        "hotwords": [
            "credit card", "creditcard", "card number", "card no", "kaartnummer",
            "creditcardnummer", "carte bancaire", "carte de crédit",
            "numéro de carte", "kreditkarte", "kartennummer", "visa",
            "mastercard", "maestro", "amex", "american express", "cvv", "cvc",
        ],
    },
    {
        "name": "Dutch citizen service number (BSN)",
        "validators": ["nl.bsn"],
        "hotwords": [
            "bsn#", "bsn", "burgerservicenummer", "citizen service number",
            "person number", "personal number", "personal numeric code",
            "person-related number", "persoonlijk nummer",
            "persoonlijke numerieke code", "persoonsgebonden", "persoonsnummer",
            "sociaal-fiscaal nummer", "social-fiscal number", "sofi",
            "sofinummer", "uniek identificatienummer", "uniek identiteitsnummer",
            "unique identification number", "unique identity number",
            "uniqueidentityno#",
        ],
    },
    {
        "name": "French social security number (NIR)",
        "validators": ["fr.nir"],
    },
    {
        "name": "Belgian national number",
        "validators": ["be.nn"],
        "hotwords": [
            "rijksregisternummer", "rijksregister", "insz", "niss", "rrn",
            "numéro national", "numéro de registre national", "registre national",
            "national number", "national register number",
        ],
    },
    {
        "name": "German tax identification number",
        "validators": ["de.idnr"],
        "hotwords": [
            "steuer-id", "steuerid", "steueridentifikationsnummer",
            "steuerliche identifikationsnummer", "identifikationsnummer", "idnr",
            "tax id", "tax identification number",
        ],
    },
    {
        "name": "Spanish national identity number (DNI)",
        "validators": ["es.dni"],
        "hotwords": [
            "dni", "documento nacional de identidad", "nif",
            "número de identificación fiscal",
        ],
    },
    {
        "name": "Italian tax code (codice fiscale)",
        "validators": ["it.codicefiscale"],
    },
]


def create_default_info_types(apps, schema_editor):
    SensitiveInfoType = apps.get_model("dlp", "SensitiveInfoType")
    SensitiveInfoType.objects.bulk_create(
        SensitiveInfoType(**info_type) for info_type in DEFAULT_INFO_TYPES
    )


class Migration(migrations.Migration):

    dependencies = [
        ("dlp", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_default_info_types, migrations.RunPython.noop),
    ]

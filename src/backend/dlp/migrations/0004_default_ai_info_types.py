from django.db import migrations

DEFAULT_AI_INFO_TYPES = [
    {
        "name": "Medical information",
        "ai_description": (
            "Information about the physical or mental health of a person: "
            "diagnoses, symptoms, treatments, medication, medical history, test "
            "results, referrals or care plans."
        ),
    },
    {
        "name": "Youth care and child protection",
        "ai_description": (
            "Information about a child or family in youth care or child "
            "protection: reports of abuse or neglect, care measures, supervision "
            "orders or out-of-home placements."
        ),
    },
    {
        "name": "Criminal records",
        "ai_description": (
            "Criminal offences of a person: convictions, suspicions, police "
            "reports, judicial data or certificates of conduct."
        ),
    },
    {
        "name": "Special categories of personal data",
        "ai_description": (
            "The racial or ethnic origin, political opinions, religious or "
            "philosophical beliefs, trade union membership, genetic or biometric "
            "data, sex life or sexual orientation of a person."
        ),
    },
    {
        "name": "Financial situation",
        "ai_description": (
            "The financial situation of a person: debts, debt counselling, "
            "income, benefits, payment arrears or bank statements."
        ),
    },
]


def create_defaults(apps, schema_editor):
    apps.get_model("dlp", "DlpSettings").objects.create()
    SensitiveInfoType = apps.get_model("dlp", "SensitiveInfoType")
    SensitiveInfoType.objects.bulk_create(
        SensitiveInfoType(detection="ai", **info_type)
        for info_type in DEFAULT_AI_INFO_TYPES
    )


class Migration(migrations.Migration):

    dependencies = [
        ("dlp", "0003_ai"),
    ]

    operations = [
        migrations.RunPython(create_defaults, migrations.RunPython.noop),
    ]

from django.db import migrations

PREVIOUS_DESCRIPTION = (
    "Information about the physical or mental health of a person: "
    "diagnoses, symptoms, treatments, medication, medical history, test "
    "results, referrals or care plans."
)
DESCRIPTION = (
    "Information about the physical or mental health of a person: "
    "diagnoses, symptoms, treatments, medication, medical history, test "
    "results including psychological and cognitive tests such as IQ scores, "
    "referrals or care plans."
)


def describe_test_results(apps, schema_editor):
    apps.get_model("dlp", "SensitiveInfoType").objects.filter(
        name="Medical information", ai_description=PREVIOUS_DESCRIPTION
    ).update(ai_description=DESCRIPTION)


class Migration(migrations.Migration):

    dependencies = [
        ("dlp", "0008_ai_images"),
    ]

    operations = [
        migrations.RunPython(describe_test_results, migrations.RunPython.noop),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("garage", "0017_reprise_sage_immobilisations"),
    ]

    operations = [
        migrations.AddField(
            model_name="immobilisation",
            name="reprise_sage_a_rapprocher",
            field=models.BooleanField(
                default=False,
                editable=False,
                verbose_name="Reprise Sage à rapprocher",
            ),
        ),
    ]

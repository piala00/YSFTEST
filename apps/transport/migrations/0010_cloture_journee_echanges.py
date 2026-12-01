import uuid

from django.conf import settings
from django.db import migrations, models


def remplir_identifiants(apps, schema_editor):
    ClotureJournee = apps.get_model("transport", "ClotureJournee")
    alias = schema_editor.connection.alias
    for cloture in ClotureJournee.objects.using(alias).filter(uid__isnull=True).iterator():
        ClotureJournee.objects.using(alias).filter(pk=cloture.pk).update(uid=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ("transport", "0009_billetterie_avancee"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="cloturejournee",
            name="uid",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(remplir_identifiants, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="cloturejournee",
            name="uid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        migrations.AddField(
            model_name="cloturejournee",
            name="site_origine",
            field=models.CharField(blank=True, default="", editable=False, max_length=10, verbose_name="Site d'origine"),
        ),
        migrations.AddField(
            model_name="cloturejournee",
            name="auteur_origine",
            field=models.CharField(blank=True, default="", editable=False, max_length=150, verbose_name="Auteur d'origine"),
        ),
        migrations.AlterUniqueTogether(
            name="cloturejournee",
            unique_together={("date", "perimetre", "site_origine")},
        ),
        migrations.AlterModelOptions(
            name="cloturejournee",
            options={"ordering": ["-date", "perimetre", "site_origine"], "verbose_name": "Clôture de journée"},
        ),
    ]

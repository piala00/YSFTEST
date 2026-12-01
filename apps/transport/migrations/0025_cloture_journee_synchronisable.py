import uuid

from django.db import migrations, models
import django.utils.timezone


def remplir_uid_clotures(apps, schema_editor):
    ClotureJournee = apps.get_model("transport", "ClotureJournee")
    alias = schema_editor.connection.alias
    for cloture in ClotureJournee.objects.using(alias).filter(uid__isnull=True).only("pk").iterator():
        ClotureJournee.objects.using(alias).filter(pk=cloture.pk).update(uid=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ("transport", "0024_canal_vente_mobile_money"),
    ]

    operations = [
        migrations.AddField(
            model_name="cloturejournee",
            name="uid",
            field=models.UUIDField(null=True, editable=False),
        ),
        migrations.RunPython(remplir_uid_clotures, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="cloturejournee",
            name="uid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        migrations.AddField(
            model_name="cloturejournee",
            name="site_origine",
            field=models.CharField(blank=True, default="", editable=False, max_length=10,
                                   verbose_name="Site d'origine"),
        ),
        migrations.AddField(
            model_name="cloturejournee",
            name="cloture_par_nom",
            field=models.CharField(blank=True, default="", max_length=150),
        ),
        migrations.AlterField(
            model_name="cloturejournee",
            name="cloture_le",
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AlterUniqueTogether(
            name="cloturejournee",
            unique_together={("date", "perimetre", "site_origine")},
        ),
    ]

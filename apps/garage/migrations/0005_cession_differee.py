import django.db.models.deletion
from django.db import migrations, models
from django.db.models import F


def reprendre_dates_facture(apps, schema_editor):
    SortieImmobilisation = apps.get_model("garage", "SortieImmobilisation")
    SortieImmobilisation.objects.filter(type_sortie="CESSION").update(
        date_facture=F("date_sortie")
    )


class Migration(migrations.Migration):
    dependencies = [
        ("garage", "0004_sorties_immobilisations"),
    ]

    operations = [
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="date_facture",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.RunPython(
            reprendre_dates_facture,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="sortieimmobilisation",
            name="ecriture_sortie",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="comptabilite.ecriture",
            ),
        ),
    ]

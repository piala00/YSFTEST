from decimal import Decimal

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("garage", "0006_depreciations_immobilisations"),
    ]

    operations = [
        migrations.AlterField(
            model_name="sortieimmobilisation",
            name="type_sortie",
            field=models.CharField(
                choices=[
                    ("CESSION", "Cession / vente"),
                    ("REBUT", "Mise au rebut / destruction sans indemnité"),
                    ("REBUT_ASSURE", "Destruction assurée — indemnité distincte"),
                ],
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="date_indemnisation",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="reference_indemnisation",
            field=models.CharField(blank=True, default="", max_length=50),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="montant_indemnite",
            field=models.DecimalField(decimal_places=0, default=Decimal("0"), max_digits=14),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="compte_produit_indemnite",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte"),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="compte_contrepartie_indemnite",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte"),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="tiers_assureur",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="commercial.tiers"),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="journal_indemnite",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.journal"),
        ),
        migrations.AddField(
            model_name="sortieimmobilisation",
            name="ecriture_indemnite",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture"),
        ),
    ]

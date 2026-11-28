import decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("commercial", "0021_synchronisation"),
        ("comptabilite", "0009_ligneecriture_employe"),
        ("garage", "0003_immobilisations"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SortieImmobilisation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("type_sortie", models.CharField(
                    choices=[("CESSION", "Cession / vente"), ("REBUT", "Mise au rebut / destruction")],
                    max_length=10,
                )),
                ("mode_comptable", models.CharField(
                    choices=[("HAO", "Opération HAO — comptes 81/82"),
                             ("COURANTE", "Cession courante — comptes 654/754")],
                    default="HAO", max_length=10,
                )),
                ("date_sortie", models.DateField()),
                ("reference_document", models.CharField(blank=True, max_length=50)),
                ("motif", models.CharField(blank=True, max_length=200)),
                ("prix_cession", models.DecimalField(decimal_places=0, default=decimal.Decimal("0"), max_digits=14)),
                ("montant_tva", models.DecimalField(decimal_places=0, default=decimal.Decimal("0"), max_digits=14)),
                ("amortissements_cumules", models.DecimalField(decimal_places=0, max_digits=14)),
                ("valeur_nette_comptable", models.DecimalField(decimal_places=0, max_digits=14)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("compte_contrepartie", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="comptabilite.compte",
                )),
                ("compte_produit_cession", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="comptabilite.compte",
                )),
                ("compte_tva", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="comptabilite.compte",
                )),
                ("compte_valeur_sortie", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    to="comptabilite.compte",
                )),
                ("cree_par", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name="+", to=settings.AUTH_USER_MODEL,
                )),
                ("ecriture_sortie", models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    to="comptabilite.ecriture",
                )),
                ("ecriture_vente", models.OneToOneField(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="comptabilite.ecriture",
                )),
                ("immobilisation", models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT, related_name="sortie",
                    to="garage.immobilisation",
                )),
                ("journal_sortie", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    to="comptabilite.journal",
                )),
                ("journal_vente", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="comptabilite.journal",
                )),
                ("tiers", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="commercial.tiers",
                )),
            ],
            options={
                "verbose_name": "Sortie d'immobilisation",
                "verbose_name_plural": "Sorties d'immobilisations",
                "ordering": ["-date_sortie", "pk"],
            },
        ),
    ]

import uuid
from decimal import Decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("comptabilite", "0009_ligneecriture_employe"),
        ("garage", "0002_magasin"),
        ("transport", "0023_billet_colis_canal_vente"),
    ]

    operations = [
        migrations.CreateModel(
            name="Immobilisation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("site_origine", models.CharField(blank=True, editable=False, max_length=10)),
                ("numero", models.CharField(blank=True, max_length=30, unique=True)),
                ("designation", models.CharField(max_length=150, verbose_name="Désignation")),
                ("reference_serie", models.CharField(blank=True, max_length=100, verbose_name="Référence / numéro de série")),
                ("emplacement", models.CharField(blank=True, max_length=100)),
                ("date_acquisition", models.DateField()),
                ("date_mise_en_service", models.DateField(blank=True, null=True)),
                ("valeur_origine", models.DecimalField(decimal_places=0, max_digits=14, verbose_name="Valeur d'origine (FCFA)")),
                ("valeur_residuelle", models.DecimalField(decimal_places=0, default=Decimal("0"), max_digits=14, verbose_name="Valeur résiduelle (FCFA)")),
                ("duree_mois", models.PositiveIntegerField(blank=True, null=True, verbose_name="Durée d'utilisation (mois)")),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("modifie_le", models.DateTimeField(auto_now=True)),
                ("compte_immobilisation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte", verbose_name="Compte d'immobilisation (classe 2)")),
                ("compte_amortissement", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte", verbose_name="Compte d'amortissement cumulé (classe 28)")),
                ("compte_dotation", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte", verbose_name="Compte de dotation (classe 68)")),
                ("ecriture_acquisition", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("journal", models.ForeignKey(blank=True, limit_choices_to={"type_journal": "OD"}, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.journal", verbose_name="Journal de dotation")),
                ("ligne_achat", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="fiche_immobilisation", to="garage.ligneachatmagasin")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("vehicule", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="immobilisations", to="transport.vehicule")),
            ],
            options={
                "verbose_name": "Immobilisation",
                "verbose_name_plural": "Fichier des immobilisations",
                "ordering": ["-date_acquisition", "numero"],
            },
        ),
        migrations.CreateModel(
            name="DotationAmortissement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date_debut", models.DateField()),
                ("date_fin", models.DateField(verbose_name="Fin de période (incluse)")),
                ("montant", models.DecimalField(decimal_places=0, max_digits=14)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("ecriture", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("immobilisation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="dotations", to="garage.immobilisation")),
            ],
            options={
                "verbose_name": "Dotation d'amortissement",
                "verbose_name_plural": "Dotations d'amortissement",
                "ordering": ["date_debut", "pk"],
                "constraints": [
                    models.UniqueConstraint(fields=("immobilisation", "date_debut", "date_fin"), name="garage_immob_dotation_periode_unique"),
                ],
            },
        ),
    ]

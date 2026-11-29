import decimal

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("comptabilite", "0009_ligneecriture_employe"),
    ]

    operations = [
        migrations.CreateModel(
            name="ScenarioFinancier",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("nom", models.CharField(max_length=100, verbose_name="Nom du scénario")),
                ("reference_debut", models.DateField(verbose_name="Réel de référence — du")),
                ("reference_fin", models.DateField(verbose_name="Réel de référence — au")),
                (
                    "projection_debut",
                    models.DateField(
                        help_text="Premier jour d'un mois, après la période de référence.",
                        verbose_name="Premier mois projeté",
                    ),
                ),
                (
                    "nombre_mois",
                    models.PositiveSmallIntegerField(
                        default=12,
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(36),
                        ],
                        verbose_name="Horizon (mois)",
                    ),
                ),
                (
                    "croissance_produits_pct",
                    models.DecimalField(
                        decimal_places=3,
                        default=decimal.Decimal("0"),
                        max_digits=7,
                        validators=[
                            django.core.validators.MinValueValidator(decimal.Decimal("-99.999")),
                            django.core.validators.MaxValueValidator(decimal.Decimal("999.999")),
                        ],
                        help_text="Hypothèse composée chaque mois, non fiscale.",
                        verbose_name="Croissance mensuelle des produits (%)",
                    ),
                ),
                (
                    "croissance_charges_pct",
                    models.DecimalField(
                        decimal_places=3,
                        default=decimal.Decimal("0"),
                        max_digits=7,
                        validators=[
                            django.core.validators.MinValueValidator(decimal.Decimal("-99.999")),
                            django.core.validators.MaxValueValidator(decimal.Decimal("999.999")),
                        ],
                        help_text="Hypothèse composée chaque mois, non fiscale.",
                        verbose_name="Croissance mensuelle des charges (%)",
                    ),
                ),
                (
                    "pas_sensibilite_pct",
                    models.DecimalField(
                        decimal_places=3,
                        default=decimal.Decimal("5"),
                        max_digits=6,
                        validators=[
                            django.core.validators.MinValueValidator(decimal.Decimal("0.001")),
                            django.core.validators.MaxValueValidator(decimal.Decimal("100")),
                        ],
                        help_text="Écart appliqué aux croissances pour les variantes prudente et favorable.",
                        verbose_name="Pas de sensibilité (points de %)",
                    ),
                ),
                (
                    "base_produits_mensuels",
                    models.DecimalField(
                        decimal_places=2, default=decimal.Decimal("0.00"), editable=False,
                        max_digits=18, verbose_name="Base mensuelle moyenne des produits",
                    ),
                ),
                (
                    "base_charges_mensuelles",
                    models.DecimalField(
                        decimal_places=2, default=decimal.Decimal("0.00"), editable=False,
                        max_digits=18, verbose_name="Base mensuelle moyenne des charges",
                    ),
                ),
                ("notes", models.TextField(blank=True)),
                ("cree_par", models.CharField(blank=True, max_length=150)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "Scénario financier",
                "verbose_name_plural": "Scénarios financiers",
                "ordering": ["-cree_le", "nom"],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(nombre_mois__gte=1, nombre_mois__lte=36), name="scn_mois_1_36"),
                    models.CheckConstraint(condition=models.Q(croissance_produits_pct__gt=decimal.Decimal("-100")), name="scn_prod_gt_m100"),
                    models.CheckConstraint(condition=models.Q(croissance_charges_pct__gt=decimal.Decimal("-100")), name="scn_chg_gt_m100"),
                    models.CheckConstraint(condition=models.Q(pas_sensibilite_pct__gt=0, pas_sensibilite_pct__lte=100), name="scn_sens_0_100"),
                    models.CheckConstraint(condition=models.Q(reference_debut__lte=models.F("reference_fin")), name="scn_ref_dates"),
                    models.CheckConstraint(condition=models.Q(projection_debut__gt=models.F("reference_fin")), name="scn_proj_apres_ref"),
                    models.CheckConstraint(condition=models.Q(base_produits_mensuels__gte=0), name="scn_base_prod_pos"),
                    models.CheckConstraint(condition=models.Q(base_charges_mensuelles__gte=0), name="scn_base_chg_pos"),
                ],
            },
        ),
    ]

# Seuil opérationnel d'usure et journal immuable des contrôles de pneus.
import uuid
from decimal import Decimal

import django.db.models.deletion
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


POSITIONS = [
    ("AV_G", "Avant gauche"), ("AV_D", "Avant droit"),
    ("AR_G", "Arrière gauche"), ("AR_D", "Arrière droit"),
    ("AR_INT_G", "Arrière intérieur gauche"), ("AR_INT_D", "Arrière intérieur droit"),
    ("AR_EXT_G", "Arrière extérieur gauche"), ("AR_EXT_D", "Arrière extérieur droit"),
    ("SECOURS", "Roue de secours"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("garage", "0012_pneus_individualises"),
    ]

    operations = [
        migrations.AddField(
            model_name="pneu",
            name="seuil_remplacement_mm",
            field=models.DecimalField(
                decimal_places=1, default=Decimal("3.0"), max_digits=4,
                validators=[
                    MinValueValidator(Decimal("0.0")),
                    MaxValueValidator(Decimal("99.9")),
                ],
                help_text="Seuil opérationnel interne, configurable par pneu ; ce n'est pas une limite réglementaire.",
                verbose_name="Seuil d'alerte d'usure (mm)",
            ),
        ),
        migrations.CreateModel(
            name="ControleUsurePneu",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("date", models.DateField()),
                ("kilometrage", models.PositiveBigIntegerField()),
                ("profondeur_mm", models.DecimalField(
                    decimal_places=1, max_digits=4, validators=[
                        MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("99.9")),
                    ], verbose_name="Profondeur restante (mm)",
                )),
                ("seuil_applique_mm", models.DecimalField(
                    decimal_places=1, max_digits=4, validators=[
                        MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("99.9")),
                    ], verbose_name="Seuil appliqué (mm)",
                )),
                ("position", models.CharField(choices=POSITIONS, max_length=12)),
                ("motif", models.CharField(blank=True, max_length=150)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("cree_par", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name="+", to=settings.AUTH_USER_MODEL,
                )),
                ("pneu", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="controles_usure",
                    to="garage.pneu",
                )),
                ("vehicule", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="controles_usure_pneus",
                    to="transport.vehicule",
                )),
            ],
            options={
                "ordering": ["-date", "-pk"],
                "verbose_name": "Contrôle d'usure de pneu",
                "verbose_name_plural": "Contrôles d'usure des pneus",
            },
        ),
        migrations.AddIndex(
            model_name="controleusurepneu",
            index=models.Index(fields=["pneu", "date"], name="gar_usure_pneu_date_idx"),
        ),
    ]

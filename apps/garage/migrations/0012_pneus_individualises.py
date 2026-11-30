# Migration des pneus individualisés et de leur historique.
import uuid
from decimal import Decimal

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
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
        ("garage", "0011_plus_value_reinvestissement"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Pneu",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("site_origine", models.CharField(blank=True, editable=False, max_length=10)),
                ("numero", models.CharField(blank=True, max_length=30, unique=True)),
                ("numero_serie", models.CharField(max_length=100, unique=True, verbose_name="Numéro de série")),
                ("marque", models.CharField(blank=True, max_length=60)),
                ("modele", models.CharField(blank=True, max_length=60, verbose_name="Modèle")),
                ("dimension", models.CharField(max_length=40)),
                ("date_achat", models.DateField(default=django.utils.timezone.localdate)),
                ("prix_achat", models.DecimalField(decimal_places=0, default=Decimal("0"), max_digits=14, verbose_name="Coût d'achat (FCFA)")),
                ("statut", models.CharField(choices=[("STOCK", "Neuf en stock"), ("USAGE", "Déposé / réutilisable"), ("MONTE", "Monté"), ("REFORME", "Réformé")], default="STOCK", max_length=10)),
                ("position", models.CharField(blank=True, choices=POSITIONS, max_length=12)),
                ("date_pose", models.DateField(blank=True, null=True)),
                ("kilometrage_pose", models.PositiveBigIntegerField(blank=True, null=True)),
                ("kilometrage_cumule", models.PositiveBigIntegerField(default=0)),
                ("comptabilise", models.BooleanField(default=False)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("article", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="pneus_individuels", to="garage.articlemagasin")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("vehicule", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="pneus_montes", to="transport.vehicule")),
            ],
            options={"ordering": ["statut", "numero"], "verbose_name": "Pneu", "verbose_name_plural": "Parc des pneus"},
        ),
        migrations.CreateModel(
            name="MouvementPneu",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("type", models.CharField(choices=[("RECEPTION", "Entrée en stock"), ("POSE", "Montage"), ("DEPOSE", "Démontage"), ("REFORME", "Réforme")], max_length=12)),
                ("date", models.DateField()),
                ("kilometrage", models.PositiveBigIntegerField(blank=True, null=True)),
                ("position", models.CharField(blank=True, choices=POSITIONS, max_length=12)),
                ("motif", models.CharField(blank=True, max_length=150)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("ecriture", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("pneu", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="mouvements", to="garage.pneu")),
                ("vehicule", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="mouvements_pneus", to="transport.vehicule")),
            ],
            options={"ordering": ["date", "pk"], "verbose_name": "Mouvement de pneu", "verbose_name_plural": "Historique des pneus"},
        ),
    ]

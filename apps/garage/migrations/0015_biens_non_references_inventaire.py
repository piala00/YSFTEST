# Déclarations des biens trouvés sur le terrain sans fiche comptable.
import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("garage", "0014_inventaire_physique_immobilisations"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="BienNonReferenceInventorie",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("reference_constatee", models.CharField(blank=True, max_length=50)),
                ("designation", models.CharField(max_length=150)),
                ("reference_serie_constatee", models.CharField(blank=True, max_length=100)),
                ("emplacement_constate", models.CharField(blank=True, max_length=100)),
                ("vehicule_immatriculation_constatee", models.CharField(blank=True, max_length=30)),
                ("etat", models.CharField(
                    choices=[
                        ("CONFORME", "Conforme"),
                        ("A_REPARER", "À réparer"),
                        ("HORS_SERVICE", "Hors service"),
                        ("A_VERIFIER", "À vérifier"),
                    ],
                    default="CONFORME",
                    max_length=14,
                )),
                ("valeur_estimee", models.DecimalField(blank=True, decimal_places=0, max_digits=14, null=True)),
                ("commentaire", models.CharField(blank=True, max_length=250)),
                ("observe_le", models.DateTimeField(default=django.utils.timezone.now)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("inventaire", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="biens_non_references",
                    to="garage.inventairephysiqueimmobilisation",
                )),
                ("observe_par", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name="+", to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "verbose_name": "Bien trouvé sans fiche d'immobilisation",
                "verbose_name_plural": "Biens trouvés sans fiche d'immobilisation",
                "ordering": ["designation", "pk"],
            },
        ),
    ]

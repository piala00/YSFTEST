# Biens trouvés lors d'un inventaire mais absents du registre des immobilisations.
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("garage", "0014_inventaire_physique_immobilisations"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="BienDecouvertInventairePhysique",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("reference", models.CharField(blank=True, max_length=30, unique=True)),
                ("designation", models.CharField(max_length=150)),
                ("quantite", models.DecimalField(decimal_places=2, default=Decimal("1"), max_digits=14)),
                ("unite", models.CharField(default="unité", max_length=20)),
                ("reference_serie", models.CharField(blank=True, max_length=100)),
                ("emplacement", models.CharField(blank=True, max_length=100)),
                ("vehicule_immatriculation", models.CharField(blank=True, max_length=30)),
                ("etat", models.CharField(choices=[("CONFORME", "Conforme"), ("A_REPARER", "À réparer"), ("HORS_SERVICE", "Hors service"), ("A_VERIFIER", "À vérifier")], max_length=14)),
                ("commentaire", models.CharField(blank=True, max_length=250)),
                ("observe_le", models.DateTimeField(auto_now_add=True)),
                ("inventaire", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="biens_decouverts", to="garage.inventairephysiqueimmobilisation")),
                ("observe_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Bien découvert sans fiche d'immobilisation",
                "verbose_name_plural": "Biens découverts sans fiche d'immobilisation",
                "ordering": ["reference", "pk"],
            },
        ),
        migrations.AddIndex(
            model_name="biendecouvertinventairephysique",
            index=models.Index(fields=["inventaire", "reference"], name="gar_inv_dec_ref_idx"),
        ),
    ]

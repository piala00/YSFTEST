# Inventaire physique du parc immobilisé : snapshot et constats sans écritures automatiques.
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("garage", "0013_controles_usure_pneus"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InventairePhysiqueImmobilisation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("reference", models.CharField(blank=True, max_length=30, unique=True)),
                ("date_inventaire", models.DateField()),
                ("intitule", models.CharField(max_length=120)),
                ("statut", models.CharField(choices=[("BROUILLON", "En cours"), ("VALIDE", "Clôturé")], default="BROUILLON", max_length=10)),
                ("commentaire", models.TextField(blank=True)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("valide_le", models.DateTimeField(blank=True, null=True)),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("valide_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Inventaire physique des immobilisations",
                "verbose_name_plural": "Inventaires physiques des immobilisations",
                "ordering": ["-date_inventaire", "-pk"],
            },
        ),
        migrations.CreateModel(
            name="LigneInventairePhysiqueImmobilisation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("numero", models.CharField(max_length=30)),
                ("designation", models.CharField(max_length=150)),
                ("reference_serie", models.CharField(blank=True, max_length=100)),
                ("emplacement", models.CharField(blank=True, max_length=100)),
                ("vehicule_immatriculation", models.CharField(blank=True, max_length=30)),
                ("valeur_origine", models.DecimalField(decimal_places=0, default=Decimal("0"), max_digits=14)),
                ("amortissements_cumules", models.DecimalField(decimal_places=0, default=0, max_digits=14)),
                ("depreciations_cumulees", models.DecimalField(decimal_places=0, default=0, max_digits=14)),
                ("valeur_nette_comptable", models.DecimalField(decimal_places=0, default=0, max_digits=14)),
                ("present", models.BooleanField(blank=True, null=True)),
                ("etat", models.CharField(blank=True, choices=[("CONFORME", "Conforme"), ("A_REPARER", "À réparer"), ("HORS_SERVICE", "Hors service"), ("A_VERIFIER", "À vérifier")], max_length=14)),
                ("reference_serie_constatee", models.CharField(blank=True, max_length=100)),
                ("emplacement_constate", models.CharField(blank=True, max_length=100)),
                ("vehicule_immatriculation_constatee", models.CharField(blank=True, max_length=30)),
                ("commentaire", models.CharField(blank=True, max_length=250)),
                ("observe_le", models.DateTimeField(blank=True, null=True)),
                ("observe_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("immobilisation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="lignes_inventaire_physique", to="garage.immobilisation")),
                ("inventaire", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lignes", to="garage.inventairephysiqueimmobilisation")),
            ],
            options={
                "verbose_name": "Ligne d'inventaire physique",
                "verbose_name_plural": "Lignes d'inventaire physique",
                "ordering": ["numero", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="ligneinventairephysiqueimmobilisation",
            constraint=models.UniqueConstraint(fields=("inventaire", "immobilisation"), name="garage_inv_phys_asset_uq"),
        ),
        migrations.AddIndex(
            model_name="ligneinventairephysiqueimmobilisation",
            index=models.Index(fields=["inventaire", "present"], name="gar_inv_phys_stat_idx"),
        ),
    ]

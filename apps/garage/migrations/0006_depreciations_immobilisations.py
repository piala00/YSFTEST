import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("comptabilite", "0009_ligneecriture_employe"),
        ("garage", "0005_cession_differee"),
    ]

    operations = [
        migrations.CreateModel(
            name="AjustementDepreciationImmobilisation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date_evaluation", models.DateField()),
                ("valeur_actuelle", models.DecimalField(decimal_places=0, max_digits=14)),
                ("valeur_comptable_avant", models.DecimalField(decimal_places=0, max_digits=14)),
                ("solde_avant", models.DecimalField(decimal_places=0, max_digits=14)),
                ("solde_apres", models.DecimalField(decimal_places=0, max_digits=14)),
                ("montant", models.DecimalField(decimal_places=0, max_digits=14)),
                ("mouvement", models.CharField(choices=[("DOTATION", "Dotation"), ("REPRISE", "Reprise")], max_length=10)),
                ("mode_comptable", models.CharField(choices=[("EXPLOITATION", "Exploitation — 6914 / 7914"), ("HAO", "Hors activités ordinaires — 853 / 863")], max_length=12)),
                ("motif", models.CharField(max_length=200)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("compte_depreciation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte")),
                ("compte_resultat", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte")),
                ("ecriture", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("immobilisation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="ajustements_depreciation", to="garage.immobilisation")),
                ("journal", models.ForeignKey(limit_choices_to={"type_journal": "OD"}, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.journal")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Ajustement de dépréciation",
                "verbose_name_plural": "Ajustements de dépréciation",
                "ordering": ["date_evaluation", "pk"],
                "indexes": [models.Index(fields=["immobilisation", "date_evaluation"], name="garage_dep_immob_date_idx")],
            },
        ),
    ]

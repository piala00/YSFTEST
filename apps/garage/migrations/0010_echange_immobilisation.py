from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("garage", "0009_unites_oeuvre"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EchangeImmobilisation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("montant_tva_achat", models.DecimalField(decimal_places=0, default=0, max_digits=14)),
                ("date_reglement", models.DateField()),
                ("reference_facture_nouvelle", models.CharField(max_length=50)),
                ("reference_reglement", models.CharField(max_length=50)),
                ("soulte_ttc", models.DecimalField(decimal_places=0, max_digits=14, verbose_name="Soulte TTC (+ à payer, - à recevoir)")),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("ancienne_sortie", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="echange", to="garage.sortieimmobilisation")),
                ("immobilisation_nouvelle", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="echange_entree", to="garage.immobilisation")),
                ("fournisseur", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="commercial.tiers")),
                ("compte_481", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte")),
                ("compte_tva_achat", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte")),
                ("journal_achat", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.journal")),
                ("journal_reglement", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.journal")),
                ("ecriture_acquisition", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("ecriture_reglement", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Échange d'immobilisations",
                "verbose_name_plural": "Échanges d'immobilisations",
                "ordering": ["-date_reglement", "pk"],
            },
        ),
    ]

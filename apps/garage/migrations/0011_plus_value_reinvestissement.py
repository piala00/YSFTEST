from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("garage", "0010_echange_immobilisation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EngagementPlusValueReinvestissement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date_constitution", models.DateField()),
                ("date_limite_remploi", models.DateField()),
                ("montant_engage", models.DecimalField(decimal_places=0, max_digits=14)),
                ("reference_fiscale", models.CharField(max_length=200)),
                ("eligibilite_fiscale_confirmee", models.BooleanField(default=False)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("compte_851", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte")),
                ("compte_152", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte")),
                ("compte_861", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.compte")),
                ("ecriture_constitution", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("journal", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.journal")),
                ("sortie", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="engagements_plus_value", to="garage.sortieimmobilisation")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Engagement de réinvestissement de plus-value",
                "verbose_name_plural": "Engagements de réinvestissement de plus-value",
                "ordering": ["-date_constitution", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="engagementplusvaluereinvestissement",
            constraint=models.UniqueConstraint(fields=("sortie",), name="garage_pv_eng_sortie_uq"),
        ),
        migrations.CreateModel(
            name="AffectationPlusValueReinvestissement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date_remploi", models.DateField()),
                ("montant_remploye", models.DecimalField(decimal_places=0, max_digits=14)),
                ("reference_remploi", models.CharField(max_length=50)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("engagement", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="affectations", to="garage.engagementplusvaluereinvestissement")),
                ("immobilisation_nouvelle", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="remplois_plus_value", to="garage.immobilisation")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Affectation d'une plus-value réinvestie",
                "verbose_name_plural": "Affectations de plus-values réinvesties",
                "ordering": ["date_remploi", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="affectationplusvaluereinvestissement",
            constraint=models.UniqueConstraint(fields=("immobilisation_nouvelle",), name="garage_pv_aff_asset_uq"),
        ),
        migrations.CreateModel(
            name="ReprisePlusValueAmortissement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("montant", models.DecimalField(decimal_places=0, max_digits=14)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("affectation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reprises", to="garage.affectationplusvaluereinvestissement")),
                ("dotation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reprises_plus_value", to="garage.dotationamortissement")),
                ("ecriture", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Reprise de plus-value par amortissement",
                "verbose_name_plural": "Reprises de plus-value par amortissement",
                "ordering": ["dotation__date_fin", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="repriseplusvalueamortissement",
            constraint=models.UniqueConstraint(fields=("dotation",), name="garage_pv_reprise_dot_uq"),
        ),
        migrations.CreateModel(
            name="ReprisePlusValueNonRemploi",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date_reprise", models.DateField()),
                ("montant", models.DecimalField(decimal_places=0, max_digits=14)),
                ("reference", models.CharField(max_length=50)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("engagement", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reprises_non_remploi", to="garage.engagementplusvaluereinvestissement")),
                ("ecriture", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="comptabilite.ecriture")),
                ("cree_par", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Reprise de plus-value non réinvestie",
                "verbose_name_plural": "Reprises de plus-values non réinvesties",
                "ordering": ["date_reprise", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="repriseplusvaluenonremploi",
            constraint=models.UniqueConstraint(fields=("engagement",), name="garage_pv_nonremploi_uq"),
        ),
    ]

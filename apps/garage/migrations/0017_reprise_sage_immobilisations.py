from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("garage", "0016_biens_decouverts_audit"),
    ]

    operations = [
        migrations.CreateModel(
            name="RepriseSageImmobilisation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_dossier", models.CharField(max_length=120)),
                ("source_code", models.CharField(max_length=50)),
                ("empreinte_source", models.CharField(max_length=64)),
                ("empreinte_erp", models.CharField(max_length=64)),
                ("donnees_source", models.JSONField(default=dict)),
                ("cree_le", models.DateTimeField(auto_now_add=True)),
                ("modifie_le", models.DateTimeField(auto_now=True)),
                ("immobilisation", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="liens_reprise_sage",
                    to="garage.immobilisation",
                )),
            ],
            options={
                "verbose_name": "Lien de reprise Sage d'une immobilisation",
                "verbose_name_plural": "Liens de reprise Sage des immobilisations",
                "ordering": ["source_dossier", "source_code"],
            },
        ),
        migrations.AddConstraint(
            model_name="reprisesageimmobilisation",
            constraint=models.UniqueConstraint(
                fields=("source_dossier", "source_code"),
                name="garage_sage_source_asset_uq",
            ),
        ),
        migrations.AddIndex(
            model_name="reprisesageimmobilisation",
            index=models.Index(fields=["source_dossier"], name="garage_sage_source_idx"),
        ),
    ]

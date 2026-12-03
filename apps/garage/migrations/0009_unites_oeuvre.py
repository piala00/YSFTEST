from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("garage", "0008_mode_amortissement_softy"),
    ]

    operations = [
        migrations.AlterField(
            model_name="immobilisation",
            name="mode_amortissement",
            field=models.CharField(
                choices=[
                    ("LINEAIRE", "Linéaire au prorata des jours"),
                    ("SOFTY", "Dégressif à taux décroissant (SOFTY)"),
                    ("UNITE_OEUVRE", "Unités d'œuvre / unités de production"),
                ],
                default="LINEAIRE",
                max_length=16,
                verbose_name="Mode d'amortissement",
            ),
        ),
        migrations.AddField(
            model_name="immobilisation",
            name="unite_oeuvre_libelle",
            field=models.CharField(blank=True, max_length=30, verbose_name="Unité d'œuvre"),
        ),
        migrations.AddField(
            model_name="immobilisation",
            name="unites_oeuvre_prevues",
            field=models.DecimalField(
                blank=True, decimal_places=3, max_digits=18, null=True,
                verbose_name="Total d'unités d'œuvre prévues",
            ),
        ),
        migrations.AddField(
            model_name="dotationamortissement",
            name="unites_oeuvre_consommees",
            field=models.DecimalField(
                blank=True, decimal_places=3, max_digits=18, null=True,
                verbose_name="Unités d'œuvre consommées",
            ),
        ),
    ]

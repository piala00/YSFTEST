from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("garage", "0007_destruction_assuree"),
    ]

    operations = [
        migrations.AddField(
            model_name="immobilisation",
            name="mode_amortissement",
            field=models.CharField(
                choices=[
                    ("LINEAIRE", "Linéaire au prorata des jours"),
                    ("SOFTY", "Dégressif à taux décroissant (SOFTY)"),
                ],
                default="LINEAIRE",
                max_length=10,
                verbose_name="Mode d'amortissement",
            ),
        ),
    ]

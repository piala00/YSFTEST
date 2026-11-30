# Add Mobile Money as an independent transport sales channel.
from django.db import migrations, models


CANAUX_VENTE = [
    ("GUICHET", "Guichet"),
    ("MOBILE_MONEY", "Mobile Money"),
    ("WEB", "En ligne — Web"),
    ("APP", "En ligne — application mobile"),
    ("REVENDEUR", "Revendeur"),
]


class Migration(migrations.Migration):

    dependencies = [
        ("transport", "0023_billet_colis_canal_vente"),
    ]

    operations = [
        migrations.AlterField(
            model_name="billet",
            name="canal_vente",
            field=models.CharField(
                choices=CANAUX_VENTE,
                default="GUICHET",
                max_length=12,
                verbose_name="Canal de vente",
            ),
        ),
        migrations.AlterField(
            model_name="colis",
            name="canal_vente",
            field=models.CharField(
                choices=CANAUX_VENTE,
                default="GUICHET",
                max_length=12,
                verbose_name="Canal de vente",
            ),
        ),
    ]

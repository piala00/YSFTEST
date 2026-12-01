"""Traçabilité et idempotence des fiches reprises depuis Sage 100."""
from django.db import models


class RepriseSageImmobilisation(models.Model):
    """Lien entre un code Sage, une fiche ERP et son instantané source."""

    source_dossier = models.CharField(max_length=120)
    source_code = models.CharField(max_length=50)
    empreinte_source = models.CharField(max_length=64)
    empreinte_erp = models.CharField(max_length=64)
    donnees_source = models.JSONField(default=dict)
    immobilisation = models.ForeignKey(
        "garage.Immobilisation",
        on_delete=models.PROTECT,
        related_name="liens_reprise_sage",
    )
    cree_le = models.DateTimeField(auto_now_add=True)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["source_dossier", "source_code"]
        verbose_name = "Lien de reprise Sage d'une immobilisation"
        verbose_name_plural = "Liens de reprise Sage des immobilisations"
        constraints = [
            models.UniqueConstraint(
                fields=("source_dossier", "source_code"),
                name="garage_sage_source_asset_uq",
            ),
        ]
        indexes = [
            models.Index(fields=["source_dossier"], name="garage_sage_source_idx"),
        ]

    def __str__(self):
        return f"{self.source_dossier}/{self.source_code} → {self.immobilisation.numero}"

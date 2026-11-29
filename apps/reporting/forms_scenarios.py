from django import forms

from apps.comptabilite.models import ScenarioFinancier
from apps.core.forms import BootstrapMixin, DateInput


class ScenarioFinancierForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = ScenarioFinancier
        fields = (
            "nom", "reference_debut", "reference_fin", "projection_debut", "nombre_mois",
            "croissance_produits_pct", "croissance_charges_pct", "pas_sensibilite_pct", "notes",
        )
        widgets = {
            "reference_debut": DateInput(),
            "reference_fin": DateInput(),
            "projection_debut": DateInput(),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

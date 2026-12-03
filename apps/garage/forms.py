from decimal import Decimal

from django import forms

from apps.commercial.models import Tiers
from apps.comptabilite.models import Journal
from apps.core.forms import BootstrapMixin, DateInput
from apps.transport.models import Depart, Vehicule

from .models import LigneReparation, OrdreReparation, Pneu, PleinCarburant


class PleinForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = PleinCarburant
        fields = ("date", "vehicule", "litres", "prix_litre", "montant", "kilometrage", "station", "depart", "paiement", "caisse",
                  "fournisseur")
        widgets = {"date": DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vehicule"].queryset = Vehicule.objects.filter(actif=True)
        self.fields["depart"].queryset = Depart.objects.exclude(statut=Depart.ANNULE).select_related("ligne")[:200]
        self.fields["caisse"].queryset = Journal.objects.filter(type_journal=Journal.TYPE_TRESORERIE)
        self.fields["fournisseur"].queryset = Tiers.objects.filter(type_tiers=Tiers.FOURNISSEUR, actif=True)
        self.fields["montant"].required = False


class OrdreForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = OrdreReparation
        fields = ("vehicule", "date_entree", "kilometrage", "panne", "intervenant")
        widgets = {"date_entree": DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vehicule"].queryset = Vehicule.objects.filter(actif=True)


class LigneReparationForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = LigneReparation
        fields = ("nature", "article", "designation", "quantite", "prix_unitaire", "paiement", "fournisseur")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fournisseur"].queryset = Tiers.objects.filter(type_tiers=Tiers.FOURNISSEUR, actif=True)
        from .models_magasin import ArticleMagasin

        self.fields["article"].queryset = ArticleMagasin.objects.filter(actif=True, quantite__gt=0)
        self.fields["designation"].required = False

    def clean(self):
        donnees = super().clean()
        article = donnees.get("article")
        if donnees.get("nature") == "MAGASIN":
            if article is None:
                self.add_error("article", "Choisissez la pièce du magasin.")
            else:
                if (donnees.get("quantite") or 0) > article.quantite:
                    self.add_error("quantite", f"{article.quantite.normalize()} en stock seulement.")
                donnees["designation"] = donnees.get("designation") or article.designation
                donnees["prix_unitaire"] = article.cout_moyen.quantize(Decimal("1"))      # coût moyen du stock
        elif not donnees.get("designation"):
            self.add_error("designation", "Indiquez la désignation.")
        return donnees



class PneuForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Pneu
        fields = ("numero_serie", "marque", "modele", "dimension", "article", "date_achat", "prix_achat", "seuil_remplacement_mm")
        widgets = {"date_achat": DateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models_magasin import ArticleMagasin
        self.fields["article"].queryset = ArticleMagasin.objects.filter(
            categorie=ArticleMagasin.PNEU, actif=True, quantite__gt=0,
        ).order_by("designation")
        self.fields["prix_achat"].required = False


class MontagePneuForm(BootstrapMixin, forms.Form):
    vehicule = forms.ModelChoiceField(queryset=Vehicule.objects.filter(actif=True))
    position = forms.ChoiceField(choices=Pneu.POSITIONS)
    date = forms.DateField(widget=DateInput())
    kilometrage = forms.IntegerField(min_value=0, label="Compteur (km)")
    motif = forms.CharField(required=False, max_length=150)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vehicule"].queryset = Vehicule.objects.filter(actif=True)


class ActionPneuForm(BootstrapMixin, forms.Form):
    date = forms.DateField(widget=DateInput())
    kilometrage = forms.IntegerField(min_value=0, required=False, label="Compteur (km)")
    motif = forms.CharField(required=False, max_length=150)



class ControleUsurePneuForm(BootstrapMixin, forms.Form):
    date = forms.DateField(widget=DateInput(), label="Date du contrôle")
    kilometrage = forms.IntegerField(min_value=0, label="Compteur du véhicule (km)")
    profondeur_mm = forms.DecimalField(
        min_value=Decimal("0.0"), max_value=Decimal("99.9"), max_digits=4, decimal_places=1,
        label="Profondeur restante (mm)",
    )
    motif = forms.CharField(required=False, max_length=150, label="Observation")

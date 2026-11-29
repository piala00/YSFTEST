"""Écrans de création et de consultation des scénarios financiers."""
import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.comptabilite.models import ScenarioFinancier

from .forms_scenarios import ScenarioFinancierForm
from .scenarios import calculer_scenario, creer_scenario


def _premier_jour_suivant(date):
    return (date.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


@login_required
def scenarios_financiers(request):
    if request.method == "POST":
        form = ScenarioFinancierForm(request.POST)
        if form.is_valid():
            try:
                scenario = creer_scenario(
                    **form.cleaned_data,
                    cree_par=request.user.get_username(),
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, f"Scénario « {scenario.nom} » enregistré. Aucune écriture comptable n'a été créée.")
                return redirect(f"{reverse('reporting:scenarios_financiers')}?scenario={scenario.pk}")
    else:
        today = timezone.localdate()
        form = ScenarioFinancierForm(initial={
            "nom": f"Scénario {today:%Y-%m}",
            "reference_debut": today.replace(month=1, day=1),
            "reference_fin": today,
            "projection_debut": _premier_jour_suivant(today),
            "nombre_mois": 12,
            "croissance_produits_pct": 0,
            "croissance_charges_pct": 0,
            "pas_sensibilite_pct": 5,
        })

    scenarios = list(ScenarioFinancier.objects.all()[:20])
    if request.GET.get("scenario"):
        scenario = get_object_or_404(ScenarioFinancier, pk=request.GET["scenario"])
    else:
        scenario = scenarios[0] if scenarios else None
    resultat = calculer_scenario(scenario) if scenario else None

    if scenario and request.GET.get("export") in ("csv", "xlsx"):
        from .views_analyses import _exporter

        entetes = [
            "Mois", "Produits projetés", "Charges projetées", "Résultat projeté",
            "Produits réels", "Charges réelles", "Résultat réel", "Écart réel − scénario",
            "Cumul projeté", "Cumul réel",
        ]
        lignes = [[
            l["mois"], l["produits_scenario"], l["charges_scenario"], l["resultat_scenario"],
            l["produits_reel"] if l["reel_disponible"] else "",
            l["charges_reelles"] if l["reel_disponible"] else "",
            l["resultat_reel"] if l["reel_disponible"] else "",
            l["ecart_reel_scenario"] if l["reel_disponible"] else "",
            l["cumul_scenario"], l["cumul_reel"] if l["reel_disponible"] else "",
        ] for l in resultat["lignes"]]
        return _exporter(
            request,
            {"du": scenario.projection_debut, "au": resultat["projection_fin"]},
            f"scenario-financier-{scenario.pk}",
            entetes,
            lignes,
            scenario=scenario.pk,
        )

    return render(request, "reporting/scenarios_financiers.html", {
        "form": form,
        "scenarios": scenarios,
        "scenario": scenario,
        "resultat": resultat,
    })

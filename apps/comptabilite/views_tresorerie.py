"""Trésorerie projetée et prévisions de trésorerie."""
import datetime
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render

from .models import Budget, PrevisionTresorerie
from .tresorerie_projetee import projection
from .views_budget import _decimal


@login_required
def tresorerie_projetee(request):
    if request.method == "POST":
        try:
            if request.POST.get("action") == "supprimer":
                PrevisionTresorerie.objects.filter(pk=request.POST.get("prevision")).delete()
            else:
                libelle = request.POST.get("libelle", "").strip()
                montant = _decimal(request.POST.get("montant"))
                if not libelle or montant <= 0:
                    raise ValidationError("Indiquez un libellé et un montant positif.")
                try:
                    date = datetime.date.fromisoformat(request.POST.get("date", ""))
                    fin = request.POST.get("jusqu_au")
                    jusqu_au = datetime.date.fromisoformat(fin) if fin else None
                except ValueError:
                    raise ValidationError("Date incorrecte.")
                PrevisionTresorerie.objects.create(
                    date=date, libelle=libelle[:100], montant=montant, jusqu_au=jusqu_au,
                    sens=PrevisionTresorerie.ENCAISSEMENT if request.POST.get("sens") == "ENCAISSEMENT"
                    else PrevisionTresorerie.DECAISSEMENT,
                    mensuelle=bool(request.POST.get("mensuelle")), cree_par=request.user.get_username())
                messages.success(request, "Prévision enregistrée.")
        except ValidationError as exc:
            for m in exc.messages:
                messages.error(request, m)
        return redirect(request.get_full_path())
    budgets = Budget.objects.filter(axe="", statut=Budget.VALIDE).select_related("exercice")
    budget = budgets.filter(pk=request.GET.get("budget")).first() if request.GET.get("budget") else None
    try:
        nombre = max(1, min(int(request.GET.get("mois") or 6), 24))
    except ValueError:
        nombre = 6
    return render(request, "comptabilite/tresorerie_projetee.html", {
        **projection(nombre_mois=nombre, budget=budget), "nombre_mois": nombre, "budgets": budgets,
        "previsions": PrevisionTresorerie.objects.all(), "sens": PrevisionTresorerie.SENS})


@login_required
def controles_cloture(request):
    """État de clôture en lecture seule, avec export fidèle des contrôles affichés."""
    from .controles import executer
    from .views_analytique import _contexte_periode

    if not request.GET.get("du") and not request.GET.get("periode") and not request.GET.get("mois"):
        params = request.GET.copy()
        params["periode"] = "exercice"
        request.GET = params
    p = _contexte_periode(request)
    resultat = executer(p["du"], p["au"])

    entetes = ["Groupe", "Contrôle", "Résultat", "Valeur", "Explication"]
    libelles_statuts = {
        "ok": "Conforme",
        "anomalie": "À corriger",
        "a_voir": "À voir",
        "erreur": "Contrôle impossible",
        "info": "Information",
    }
    lignes = [
        [g["groupe"], c["titre"], libelles_statuts.get(c["statut"], c["statut"]), c["valeur"], c["detail"]]
        for g in resultat["groupes"] for c in g["lignes"]
    ]
    export = request.GET.get("export")
    nom = f"controles-cloture-{p['du']}-{p['au']}"
    criteres = [
        ("Écran", request.path),
        ("Période du", p["du"].isoformat()),
        ("Période au", p["au"].isoformat()),
        ("Nature", "Contrôles en lecture seule"),
    ]
    if export == "csv":
        from .views_analytique import _csv

        def texte_csv(valeur):
            # Les détails peuvent contenir un libellé externe ou un message d'exception.
            # Empêcher qu'une cellule textuelle soit interprétée comme une formule par Excel.
            if isinstance(valeur, str) and valeur.startswith(("=", "+", "-", "@", "\t", "\r")):
                return "'" + valeur
            return valeur

        lignes_csv = [
            [texte_csv(l[0]), texte_csv(l[1]), texte_csv(l[2]), l[3], texte_csv(l[4])]
            for l in lignes
        ]
        return _csv(nom, entetes, lignes_csv)
    if export == "xlsx":
        from apps.reporting.exports import exporter_excel

        return exporter_excel(nom, entetes, lignes, criteres)

    filtres = {**p["autres_params"], "du": p["du"].isoformat(), "au": p["au"].isoformat()}
    p["export_url"] = request.path + "?" + urlencode({**filtres, "export": "csv"})
    p["excel_url"] = request.path + "?" + urlencode({**filtres, "export": "xlsx"})
    return render(request, "comptabilite/controles_cloture.html", {**p, **resultat})

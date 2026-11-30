from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from apps.commercial.models import Tiers
from apps.comptabilite.forms import PeriodeForm
from apps.comptabilite.views import _export_csv

from . import services


@login_required
def dashboard(request):
    from django.conf import settings
    from apps.core.models import Societe

    # Accueil du reporting = celui du métier. Dans le logiciel Transport (édition transport, ou
    # société en activité transport), on sert le tableau de bord transport : jamais le dashboard
    # commercial (qui référence des écrans de commerce absents du logiciel Transport).
    if settings.ERP_EDITION == "transport" or Societe.get().activite == Societe.ACTIVITE_TRANSPORT:
        from .views_analyses import transport_tableau_de_bord

        return transport_tableau_de_bord(request)
    data = services.tableau_de_bord()
    graph = {
        "labels": [m["mois"] for m in data["ca_mensuel"]],
        "ventes": [float(m["montant"]) for m in data["ca_mensuel"]],
        "achats": [float(m["montant"]) for m in data["achats_mensuels"]],
        "clients": [c["tiers__nom"] for c in data["top_clients"]],
        "clients_ca": [float(c["total"]) for c in data["top_clients"]],
    }
    return render(request, "reporting/dashboard.html", {"d": data, "graph_json": graph})


@login_required
def ventes(request):
    form, p = PeriodeForm.depuis_requete(request, avec_comptes=False)
    par_client = services.ventes_par_client(p["date_debut"], p["date_fin"])
    par_article = services.ventes_par_article(p["date_debut"], p["date_fin"])
    export = request.GET.get("export")
    if export == "clients":
        return _export_csv("ventes_clients", ["Code", "Client", "Nb factures", "CA HT", "TTC", "Encours"],
                           [[l["tiers"].code, l["tiers"].nom, l["nb"], l["ca_ht"], l["ttc"], l["encours"]] for l in par_client])
    if export == "articles":
        return _export_csv("ventes_articles", ["Référence", "Désignation", "Quantité", "CA HT", "Marge", "Taux marge %"],
                           [[a["article__reference"], a["article__designation"], a["quantite"], a["total"],
                             a["marge"], round(a["taux_marge"], 2)] for a in par_article])
    return render(request, "reporting/ventes.html", {
        "form": form, "par_client": par_client, "par_article": par_article, "p": p,
        "total_ca": sum(l["ca_ht"] for l in par_client),
        "serie_json": [{"mois": m["mois"], "montant": float(m["montant"])}
                                  for m in services.ca_mensuel(p["date_debut"], p["date_fin"])],
    })


@login_required
def balance_agee(request):
    import datetime

    from django.utils.dateparse import parse_date

    type_tiers = request.GET.get("type", Tiers.CLIENT)
    date = parse_date(request.GET.get("date") or "") or datetime.date.today()
    g = request.GET
    data = services.balance_agee(type_tiers, date, tiers=g.get("tiers") or None,
                                 d_apres=g.get("d_apres") or services.D_APRES_ECRITURE,
                                 delais=(g.get("delai1"), g.get("delai2"), g.get("delai3")) if g.get("delai1") else services.DELAIS_SAGE)
    return render(request, "reporting/balance_agee.html", {"data": data, "type_tiers": type_tiers, "date": date})


@login_required
def achats(request):
    form, p = PeriodeForm.depuis_requete(request, avec_comptes=False)
    lignes = services.achats_par_fournisseur(p["date_debut"], p["date_fin"])
    if request.GET.get("export") == "csv":
        return _export_csv("achats_fournisseurs", ["Code", "Fournisseur", "Nb factures", "Achats HT", "TTC", "Reste à payer"],
                           [[l["tiers"].code, l["tiers"].nom, l["nb"], l["ca_ht"], l["ttc"], l["encours"]] for l in lignes])
    return render(request, "reporting/achats.html", {"form": form, "lignes": lignes, "p": p,
                                                     "total": sum(l["ca_ht"] for l in lignes)})


@login_required
def statistique(request, code):
    """Etat de la Gestion commerciale (Etat › Analyse, Statistiques, Relevés, Listes)."""
    from django.http import Http404

    from . import statistiques

    if code not in statistiques.ETATS:
        raise Http404
    form, p = PeriodeForm.depuis_requete(request, avec_comptes=False)
    etat = statistiques.calculer(code, p["date_debut"], p["date_fin"],
                                 **{k: request.GET.get(k) for k in ("tiers", "depot", "famille", "article")})
    export = request.GET.get("export")
    if export in ("csv", "xlsx"):
        cles = list(etat["colonnes"])
        if export == "xlsx":
            from apps.comptabilite.views_analytique import _xlsx

            lignes = [[ligne.get(colonne[0]) for colonne in cles] for ligne in etat["lignes"]]
            if etat["totaux"] and etat["lignes"]:
                lignes.append([
                    "Total" if index == 0 else etat["totaux"].get(colonne[0])
                    for index, colonne in enumerate(cles)
                ])
            nom = f"{code}-{p['date_debut']}-{p['date_fin']}"
            return _xlsx(nom, [colonne[1] for colonne in cles], lignes, titre_feuille=etat["titre"])

        from apps.core.templatetags.erp import cellule

        return _export_csv(code, [colonne[1] for colonne in cles],
                           [[cellule(ligne, colonne) for colonne in cles] for ligne in etat["lignes"]])

    # Le lien Excel conserve tous les filtres actifs, y compris ceux qui ne font pas partie
    # du formulaire de période (tiers, dépôt, famille et article).
    params = request.GET.copy()
    params["date_debut"] = p["date_debut"].isoformat()
    params["date_fin"] = p["date_fin"].isoformat()
    params["export"] = "xlsx"
    return render(request, "reporting/statistique.html", {
        "form": form, "p": p, "etat": etat, "code": code,
        "export_xlsx_url": f"?{params.urlencode()}",
    })


@login_required
def rapport_commercial(request):
    """Rapport commercial journalier : ventes, encaissements, hors recettes, sorties, solde de caisse."""
    import datetime

    from django.utils.dateparse import parse_date

    from apps.comptabilite.models import Journal

    jour = parse_date(request.GET.get("date") or "") or datetime.date.today()
    journal = Journal.objects.filter(pk=request.GET.get("caisse")).first() if request.GET.get("caisse") else None
    from apps.commercial.models import Reglement

    return render(request, "reporting/rapport_commercial.html", {"r": services.rapport_commercial(jour, journal),
                                                                 "modes": Reglement.MODES})

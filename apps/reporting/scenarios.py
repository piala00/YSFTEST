"""Scénarios financiers multi-mois fondés sur les écritures générales validées.

Le modèle est volontairement global à la société dans ce premier lot. Les axes analytiques restent disponibles dans
les états existants ; aucune ventilation estimée ni aucune écriture comptable n'est créée par une projection.
"""
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.comptabilite.models import ScenarioFinancier

from . import analyses

ZERO = Decimal("0")
UN = Decimal("1")
CENT = Decimal("100")
CROISSANCE_MIN = Decimal("-99.999")
CROISSANCE_MAX = Decimal("999.999")


def _fcfa(valeur):
    return Decimal(valeur or ZERO).quantize(UN, rounding=ROUND_HALF_UP)


def _mois_suivants(debut, nombre):
    mois, courant = [], debut.replace(day=1)
    for _ in range(nombre):
        mois.append(courant)
        courant = (courant.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return mois


def _croissance_bornee(valeur):
    return min(CROISSANCE_MAX, max(CROISSANCE_MIN, Decimal(valeur)))


def _projeter(base_produits, base_charges, croissance_produits, croissance_charges, mois):
    produits, charges, lignes = base_produits, base_charges, []
    facteur_produits = UN + croissance_produits / CENT
    facteur_charges = UN + croissance_charges / CENT
    for periode in mois:
        produits = _fcfa(produits * facteur_produits)
        charges = _fcfa(charges * facteur_charges)
        lignes.append({
            "mois": periode,
            "produits": produits,
            "charges": charges,
            "resultat": produits - charges,
        })
    return lignes


def creer_scenario(
    *, nom, reference_debut, reference_fin, projection_debut, nombre_mois=12,
    croissance_produits_pct=ZERO, croissance_charges_pct=ZERO,
    pas_sensibilite_pct=Decimal("5"), notes="", cree_par="",
):
    """Fige la moyenne mensuelle du réel de référence puis enregistre les hypothèses."""
    scenario = ScenarioFinancier(
        nom=nom,
        reference_debut=reference_debut,
        reference_fin=reference_fin,
        projection_debut=projection_debut,
        nombre_mois=nombre_mois,
        croissance_produits_pct=croissance_produits_pct,
        croissance_charges_pct=croissance_charges_pct,
        pas_sensibilite_pct=pas_sensibilite_pct,
        notes=notes,
        cree_par=cree_par,
    )
    scenario.full_clean()

    mois_reference = analyses.mois_de(reference_debut, reference_fin, limite=37)
    if not mois_reference:
        raise ValidationError("La période de référence ne contient aucun mois.")
    if len(mois_reference) > 36:
        raise ValidationError("La période de référence ne peut pas dépasser 36 mois.")

    reel = analyses.evolution_societe(reference_debut, reference_fin)["lignes"]
    total_produits = sum((l["produits"] for l in reel), ZERO)
    total_charges = sum((l["charges"] for l in reel), ZERO)
    if total_produits < ZERO or total_charges < ZERO:
        raise ValidationError(
            "Les soldes nets des classes 7 et 6 sont négatifs : corrigez la période de référence avant projection."
        )
    if total_produits + total_charges <= ZERO:
        raise ValidationError(
            "Aucune charge ni aucun produit validé en classes 6 et 7 sur la période de référence."
        )

    nombre = Decimal(len(reel))
    scenario.base_produits_mensuels = _fcfa(total_produits / nombre)
    scenario.base_charges_mensuelles = _fcfa(total_charges / nombre)
    scenario.full_clean()
    with transaction.atomic():
        scenario.save()
    return scenario


def calculer_scenario(scenario, date_reference=None):
    """Retourne la projection centrale, le réel des mois clos et trois variantes de sensibilité."""
    date_reference = date_reference or timezone.localdate()
    mois = _mois_suivants(scenario.projection_debut, scenario.nombre_mois)
    projection_fin = analyses.fin_de_mois(mois[-1])
    reel = analyses.evolution_societe(mois[0], projection_fin)["lignes"]
    reel_par_mois = {l["mois"]: l for l in reel}

    central = _projeter(
        scenario.base_produits_mensuels,
        scenario.base_charges_mensuels,
        scenario.croissance_produits_pct,
        scenario.croissance_charges_pct,
        mois,
    )
    lignes, cumul_scenario, cumul_reel = [], ZERO, ZERO
    for prevision in central:
        cumul_scenario += prevision["resultat"]
        reel_mois = reel_par_mois.get(prevision["mois"], {})
        reel_disponible = analyses.fin_de_mois(prevision["mois"]) <= date_reference
        if reel_disponible:
            produits_reel = reel_mois.get("produits", ZERO)
            charges_reelles = reel_mois.get("charges", ZERO)
            resultat_reel = reel_mois.get("resultat", produits_reel - charges_reelles)
            cumul_reel += resultat_reel
            ecart = resultat_reel - prevision["resultat"]
            ecart_cumule = cumul_reel - cumul_scenario
        else:
            produits_reel = charges_reelles = resultat_reel = ecart = ecart_cumule = None
        lignes.append({
            "mois": prevision["mois"],
            "produits_scenario": prevision["produits"],
            "charges_scenario": prevision["charges"],
            "resultat_scenario": prevision["resultat"],
            "cumul_scenario": cumul_scenario,
            "produits_reel": produits_reel,
            "charges_reelles": charges_reelles,
            "resultat_reel": resultat_reel,
            "ecart_reel_scenario": ecart,
            "cumul_reel": cumul_reel if reel_disponible else None,
            "ecart_cumule": ecart_cumule,
            "reel_disponible": reel_disponible,
        })

    mois_reels = [l for l in lignes if l["reel_disponible"]]
    resultat_scenario_reel = sum((l["resultat_scenario"] for l in mois_reels), ZERO)
    totaux = {
        "produits_scenario": sum((l["produits_scenario"] for l in lignes), ZERO),
        "charges_scenario": sum((l["charges_scenario"] for l in lignes), ZERO),
        "resultat_scenario": sum((l["resultat_scenario"] for l in lignes), ZERO),
        "produits_reel": sum((l["produits_reel"] for l in mois_reels), ZERO),
        "charges_reelles": sum((l["charges_reelles"] for l in mois_reels), ZERO),
        "resultat_reel": sum((l["resultat_reel"] for l in mois_reels), ZERO),
        "resultat_scenario_mois_reels": resultat_scenario_reel,
        "ecart_reel_scenario": sum((l["resultat_reel"] - l["resultat_scenario"] for l in mois_reels), ZERO),
        "mois_reels": len(mois_reels),
    }

    pas = scenario.pas_sensibilite_pct
    croissance_produits = scenario.croissance_produits_pct
    croissance_charges = scenario.croissance_charges_pct
    variantes = [
        ("Prudent", _croissance_bornee(croissance_produits - pas), _croissance_bornee(croissance_charges + pas)),
        ("Central", croissance_produits, croissance_charges),
        ("Favorable", _croissance_bornee(croissance_produits + pas), _croissance_bornee(croissance_charges - pas)),
    ]
    sensibilite = []
    for nom, taux_produits, taux_charges in variantes:
        projection = _projeter(
            scenario.base_produits_mensuels, scenario.base_charges_mensuels,
            taux_produits, taux_charges, mois,
        )
        produits = sum((l["produits"] for l in projection), ZERO)
        charges = sum((l["charges"] for l in projection), ZERO)
        sensibilite.append({
            "nom": nom,
            "croissance_produits_pct": taux_produits,
            "croissance_charges_pct": taux_charges,
            "produits": produits,
            "charges": charges,
            "resultat": produits - charges,
        })
    return {
        "lignes": lignes,
        "projection_fin": projection_fin,
        "totaux": totaux,
        "sensibilite": sensibilite,
        "date_reference": date_reference,
    }

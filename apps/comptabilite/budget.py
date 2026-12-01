"""Budgets et état budget / réel.

Le réel vient du même moteur que la comptabilité analytique (écritures générales validées, classes 6 et 7) : un montant
réel se retrouve au franc près dans la balance analytique ou générale. Le budget est saisi par mois de l'exercice ;
sur une période, on retient les mois entiers qu'elle couvre. Montants positifs : produits (7) et charges (6).
Écart = réel − budget ; il est favorable si les produits dépassent le budget ou si les charges restent en dessous.
Ce qui n'est prévu par aucune ligne apparaît en « hors budget » : rien n'est perdu.
"""
import datetime
from collections import OrderedDict
from decimal import InvalidOperation, ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError

from . import plan_analytique as pa
from .models import LigneBudget

ZERO = Decimal("0")


def mois_exercice(exercice):
    """Premiers jours des mois de l'exercice (12 au plus : colonnes m01…m12)."""
    mois, d = [], exercice.date_debut.replace(day=1)
    while d <= exercice.date_fin and len(mois) < 12:
        mois.append(d)
        d = (d.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return mois


def verifier_ligne(budget, element, compte, exclure=None):
    compte = (compte or "").strip()
    if not compte.isdigit() or compte[0] not in "67":
        raise ValidationError("Le compte doit être un compte (ou une racine) de charges 6 ou de produits 7.")
    if budget.axe and not element:
        raise ValidationError("Choisissez l'élément du plan analytique.")
    autres = budget.lignes.filter(element=element or "").exclude(pk=exclure)
    for l in autres:
        if l.compte.startswith(compte) or compte.startswith(l.compte):
            raise ValidationError(f"Le compte {compte} recoupe la ligne {l.compte} déjà budgétée pour cet élément "
                                  "(le réel serait compté deux fois).")
    return compte


def repartir(montant_annuel, nb_mois=12):
    """Montant annuel réparti par mois, au franc près (le dernier mois prend l'arrondi)."""
    montant = Decimal(str(montant_annuel or 0))
    part = (montant / nb_mois).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return [part] * (nb_mois - 1) + [montant - part * (nb_mois - 1)]


def _cle(valeur):
    return "" if valeur is None else str(valeur)


def _indices_mois(budget, debut, fin):
    """Rangs (0…11) des mois de l'exercice entièrement ou partiellement couverts par la période."""
    return [i for i, m in enumerate(mois_exercice(budget.exercice)) if debut.replace(day=1) <= m <= fin]


def rapport(budget, debut, fin):
    """Budget / réel de chaque ligne, sous-totaux par élément, total, et réel hors budget."""
    indices = _indices_mois(budget, debut, fin)
    lignes = list(budget.lignes.all())
    par_element = {}
    for l in lignes:
        par_element.setdefault(l.element, []).append(l)
    for ls in par_element.values():
        ls.sort(key=lambda l: -len(l.compte))                     # la racine la plus précise d'abord
    reel = {l.pk: ZERO for l in lignes}
    hors = OrderedDict()
    for f in pa.faits(debut, fin):
        for cle, montant in (pa.parts(f, budget.axe) if budget.axe else [(None, f["montant"])]):
            element = _cle(cle) if budget.axe else ""
            valeur = montant if f["produit"] else -montant
            ligne = next((l for l in par_element.get(element, []) if f["compte"].startswith(l.compte)), None)
            if ligne is not None:
                reel[ligne.pk] += valeur
            else:
                hors.setdefault((element, f["compte"][:2]), ZERO)
                hors[(element, f["compte"][:2])] += valeur
    noms = pa.libelles(budget.axe, [pa.cle_depuis_url(budget.axe, e) for e in par_element if e]) if budget.axe else {}
    nom = (lambda e: noms.get(pa.cle_depuis_url(budget.axe, e), e) if e else ("Non affecté" if budget.axe else "Société"))

    def ligne_rapport(element, compte, libelle, prevu, realise, produit):
        ecart = realise - prevu
        return {"element": element, "element_nom": nom(element), "compte": compte, "libelle": libelle, "produit": produit,
                "budget": prevu, "reel": realise, "ecart": ecart,
                "taux": round(100 * realise / prevu) if prevu else None,
                "favorable": (ecart >= 0) if produit else (ecart <= 0)}

    sortie = [ligne_rapport(l.element, l.compte, l.libelle, sum((l.mois[i] for i in indices), ZERO), reel[l.pk], l.produit)
              for l in lignes]
    hors_budget = [ligne_rapport(e, racine, "Hors budget", ZERO, v, racine.startswith("7"))
                   for (e, racine), v in hors.items() if v]
    elements = OrderedDict()
    for r in sortie + hors_budget:
        g = elements.setdefault(r["element"], {"element": r["element"], "element_nom": r["element_nom"],
                                               "budget_produits": ZERO, "reel_produits": ZERO,
                                               "budget_charges": ZERO, "reel_charges": ZERO})
        sens = "produits" if r["produit"] else "charges"
        g[f"budget_{sens}"] += r["budget"]
        g[f"reel_{sens}"] += r["reel"]
    for g in elements.values():
        g["budget_resultat"] = g["budget_produits"] - g["budget_charges"]
        g["reel_resultat"] = g["reel_produits"] - g["reel_charges"]
        g["ecart_resultat"] = g["reel_resultat"] - g["budget_resultat"]
    total = {k: sum((g[k] for g in elements.values()), ZERO)
             for k in ("budget_produits", "reel_produits", "budget_charges", "reel_charges", "budget_resultat",
                       "reel_resultat", "ecart_resultat")}
    return {"lignes": sortie, "hors_budget": hors_budget, "elements": sorted(elements.values(), key=lambda g: g["element_nom"]),
            "total": total, "mois": [mois_exercice(budget.exercice)[i] for i in indices]}


def preremplir(budget, exercice_reference, hausse_pct=0):
    """Crée les lignes manquantes à partir du réel d'un autre exercice (par élément et racine à 2 chiffres),
    mois par mois, augmenté de hausse_pct %. Ne modifie jamais une ligne existante. Renvoie le nombre de lignes créées."""
    coef = 1 + Decimal(str(hausse_pct or 0)) / 100
    debut, fin = exercice_reference.date_debut, exercice_reference.date_fin
    mois_ref = mois_exercice(exercice_reference)
    cumuls = OrderedDict()
    for f in pa.faits(debut, fin):
        rang = next((i for i, m in reversed(list(enumerate(mois_ref))) if f["date"] >= m), 0)
        for cle, montant in (pa.parts(f, budget.axe) if budget.axe else [(None, f["montant"])]):
            if budget.axe and cle is None:
                continue
            cle_l = (_cle(cle) if budget.axe else "", f["compte"][:2])
            cumuls.setdefault(cle_l, [ZERO] * 12)
            cumuls[cle_l][rang] += montant if f["produit"] else -montant
    existantes = {(l.element, l.compte) for l in budget.lignes.all()}
    creees = 0
    for (element, racine), valeurs in cumuls.items():
        if (element, racine) in existantes or any(e == element and (c.startswith(racine) or racine.startswith(c))
                                                  for e, c in existantes):
            continue
        l = LigneBudget(budget=budget, element=element, compte=racine, libelle="Réel " + exercice_reference.code)
        for i, v in enumerate(valeurs):
            setattr(l, LigneBudget.MOIS[i], (v * coef).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        l.save()
        creees += 1
    return creees


def elements_proposes(axe, exercice):
    """Éléments du plan à proposer à la saisie : ceux mouvementés sur l'exercice et le précédent."""
    if not axe:
        return []
    debut = exercice.date_debut.replace(year=exercice.date_debut.year - 1)
    cles = {c for f in pa.faits(debut, exercice.date_fin) for c, _ in pa.parts(f, axe) if c is not None}
    noms = pa.libelles(axe, list(cles))
    return sorted(((_cle(c), noms.get(c, str(c))) for c in cles), key=lambda x: x[1])


def _normaliser_chocs(valeurs, libelle):
    """Variations de sensibilité saisies par l'utilisateur, en pourcentage."""
    if valeurs is None:
        return None
    resultat = []
    for valeur in valeurs:
        try:
            nombre = Decimal(str(valeur))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError(f"Variation {libelle} incorrecte.")
        if not nombre.is_finite() or nombre < Decimal("-100") or nombre > Decimal("1000"):
            raise ValidationError(f"Chaque variation {libelle} doit être comprise entre -100 % et 1 000 %.")
        if nombre in resultat:
            raise ValidationError(f"Les variations {libelle} ne doivent pas être répétées.")
        resultat.append(nombre)
    if not 1 <= len(resultat) <= 7:
        raise ValidationError(f"Saisissez de 1 à 7 variations {libelle}.")
    return resultat


def comparatif(budgets, debut, fin, chocs_produits=None, chocs_charges=None):
    """Compare des budgets du même exercice et du même axe, mois par mois et en cumul.

    Le réel est lu une seule fois dans les écritures générales validées (classes 6 et 7).
    Les sensibilités sont des hypothèses volatiles : elles ne créent ni budget, ni écriture,
    ni prévision persistée.
    """
    budgets = list(budgets)
    if not budgets:
        raise ValidationError("Sélectionnez au moins un budget.")
    if len({b.pk for b in budgets}) != len(budgets):
        raise ValidationError("Un même budget ne peut être sélectionné deux fois.")
    if len({(b.exercice_id, b.axe) for b in budgets}) != 1:
        raise ValidationError("Les budgets comparés doivent appartenir au même exercice et au même plan analytique.")

    exercice = budgets[0].exercice
    if debut > fin:
        raise ValidationError("La date de début doit précéder la date de fin.")
    if debut < exercice.date_debut or fin > exercice.date_fin:
        raise ValidationError("La période doit rester comprise dans l'exercice des budgets.")

    if (chocs_produits is None) != (chocs_charges is None):
        raise ValidationError("Renseignez les variations Produits et Charges ensemble, ou laissez les deux champs vides.")
    chocs_produits = _normaliser_chocs(chocs_produits, "des produits")
    chocs_charges = _normaliser_chocs(chocs_charges, "des charges")

    tous_mois = mois_exercice(exercice)
    rangs = {(m.year, m.month): i + 1 for i, m in enumerate(tous_mois)}
    mois = [m for m in tous_mois if debut.replace(day=1) <= m <= fin]
    reel_mensuel = {(m.year, m.month): {"produits": ZERO, "charges": ZERO} for m in mois}

    axe = budgets[0].axe
    for fait in pa.faits(debut, fin):
        cle_mois = (fait["date"].year, fait["date"].month)
        if cle_mois not in reel_mensuel:
            continue
        repartition = pa.parts(fait, axe) if axe else [(None, fait["montant"])]
        for _element, montant in repartition:
            if fait["produit"]:
                reel_mensuel[cle_mois]["produits"] += montant
            else:
                reel_mensuel[cle_mois]["charges"] -= montant

    scenarios = []
    for budget in budgets:
        lignes = list(budget.lignes.all())
        mensuel = []
        cumul_budget_produits = cumul_budget_charges = ZERO
        cumul_reel_produits = cumul_reel_charges = ZERO

        for date_mois in mois:
            rang = rangs[(date_mois.year, date_mois.month)]
            champ = f"m{rang:02d}"
            budget_produits = sum((getattr(l, champ) for l in lignes if l.produit), ZERO)
            budget_charges = sum((getattr(l, champ) for l in lignes if not l.produit), ZERO)
            reel = reel_mensuel[(date_mois.year, date_mois.month)]
            reel_produits, reel_charges = reel["produits"], reel["charges"]
            budget_resultat = budget_produits - budget_charges
            reel_resultat = reel_produits - reel_charges
            ecart_resultat = reel_resultat - budget_resultat

            cumul_budget_produits += budget_produits
            cumul_budget_charges += budget_charges
            cumul_reel_produits += reel_produits
            cumul_reel_charges += reel_charges
            mensuel.append({
                "date": date_mois,
                "budget_produits": budget_produits,
                "reel_produits": reel_produits,
                "budget_charges": budget_charges,
                "reel_charges": reel_charges,
                "budget_resultat": budget_resultat,
                "reel_resultat": reel_resultat,
                "ecart_resultat": ecart_resultat,
                "cumul_budget_resultat": cumul_budget_produits - cumul_budget_charges,
                "cumul_reel_resultat": cumul_reel_produits - cumul_reel_charges,
                "cumul_ecart_resultat": (
                    cumul_reel_produits - cumul_reel_charges
                    - cumul_budget_produits + cumul_budget_charges
                ),
            })

        total = {
            "budget_produits": cumul_budget_produits,
            "reel_produits": cumul_reel_produits,
            "budget_charges": cumul_budget_charges,
            "reel_charges": cumul_reel_charges,
            "budget_resultat": cumul_budget_produits - cumul_budget_charges,
            "reel_resultat": cumul_reel_produits - cumul_reel_charges,
            "ecart_resultat": (
                cumul_reel_produits - cumul_reel_charges
                - cumul_budget_produits + cumul_budget_charges
            ),
        }

        sensibilite = []
        if chocs_produits is not None:
            for choc_produits in chocs_produits:
                cellules = []
                for choc_charges in chocs_charges:
                    resultat = (
                        total["budget_produits"] * (Decimal("1") + choc_produits / 100)
                        - total["budget_charges"] * (Decimal("1") + choc_charges / 100)
                    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    cellules.append({
                        "choc_charges": choc_charges,
                        "resultat": resultat,
                        "ecart_reel": resultat - total["reel_resultat"],
                    })
                sensibilite.append({"choc_produits": choc_produits, "cellules": cellules})

        scenarios.append({
            "budget": budget,
            "mensuel": mensuel,
            "total": total,
            "sensibilite": sensibilite,
        })

    return {
        "mois": mois,
        "scenarios": scenarios,
        "chocs_produits": chocs_produits or [],
        "chocs_charges": chocs_charges or [],
        "axe": axe,
        "exercice": exercice,
    }

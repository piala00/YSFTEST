"""Pré-contrôle en lecture seule des exports Sage 100 Comptabilité (.MAE).

Le module ne se connecte jamais à SQL Server et ne modifie aucune base. Il
vérifie les référentiels, les mouvements 2/28 et les totaux exportés avant
toute correspondance ou reprise du parc immobilisé.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .reprise_sage_csv import ErreurExportCSV, _decimaliser, _lire_csv


FICHIERS_MAE_REQUIS = {
    "02_comptes_generaux.csv": ("CG_Num", "CG_Type", "CG_Intitule", "N_Nature"),
    "03_journaux.csv": ("JO_Num", "JO_Intitule", "JO_Type"),
    "04_sections_analytiques.csv": ("N_Analytique", "CA_Num", "CA_Intitule", "CA_Type"),
    "05_repartitions_analytiques.csv": (
        "CG_Num", "N_Analytique", "CA_Num", "CG_ATRepart", "CG_AVRepart",
    ),
    "06_mouvements_comptes_2_28.csv": (
        "JO_Num", "EC_No", "EC_NoLink", "JM_Date", "EC_Jour", "EC_Piece",
        "CG_Num", "EC_Sens", "EC_Montant", "EC_CType", "EC_ANType",
    ),
    "07_soldes_comptes_2_28.csv": (
        "CG_Num", "EC_CType", "nombre_lignes", "total_debit", "total_credit",
        "solde_debit_moins_credit", "date_arret",
    ),
    "08_mouvements_journaux.csv": ("JO_Num", "JM_Date", "JM_Cloture", "JM_Impression"),
    "09_mouvements_analytiques.csv": (
        "EC_No", "CG_Num", "JO_Num", "JM_Date", "EC_Sens", "EC_Montant",
        "EC_CType", "EC_ANType", "N_Analytique", "EA_Ligne", "CA_Num",
        "EA_Montant", "EA_Quantite",
    ),
}


def _cle(valeur: str) -> str:
    return (valeur or "").strip().upper()


def _entier(valeur: str, libelle: str, erreurs: list[str], ligne: int, defaut=None):
    texte = (valeur or "").strip()
    if not texte:
        return defaut
    try:
        nombre = Decimal(texte)
        if not nombre.is_finite() or nombre != nombre.to_integral_value():
            raise ValueError
        return int(nombre)
    except (InvalidOperation, ValueError):
        erreurs.append(f"{libelle} ligne {ligne} : entier invalide ({texte!r}).")
        return defaut


def _date(valeur: str):
    texte = (valeur or "").strip()
    if not texte:
        return None
    for format_date in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(texte[:10], format_date).date()
        except ValueError:
            continue
    return None


def _montants_equivalents(a: Decimal, b: Decimal) -> bool:
    # EC_Montant peut être stocké comme flottant dans Sage ; une tolérance
    # d'un centime évite les faux écarts binaires sans masquer un écart comptable.
    return abs(a - b) <= Decimal("0.01")


def auditer_dossier_mae(
    dossier,
    separateur: str = "auto",
    rapport_immobilisations: dict | None = None,
) -> dict:
    """Contrôle les exports .MAE et, facultativement, les références du rapport .IMO.

    Les comptes de classe 2 sont rapprochés séparément par EC_CType afin de ne
    jamais fusionner implicitement les écritures normales et centralisées.
    Les écarts brut .IMO / solde net .MAE sont indicatifs, jamais assimilés à
    une égalité attendue.
    """
    racine = Path(dossier).expanduser()
    erreurs: list[str] = []
    avertissements = [
        "Pré-contrôle strictement en lecture seule : aucune base Sage ou ERP n'est modifiée.",
        "Les mouvements sont limités aux comptes commençant par 2 (immobilisations et amortissements).",
        "Les écritures normales (EC_CType=0) et centralisées (EC_CType=1) restent séparées.",
        "EC_NoLink et EC_ANType sont conservés pour contrôler les reports à nouveau.",
        "Le solde net du grand livre ne doit pas être assimilé à la valeur brute d'acquisition .IMO.",
        "Aucune correspondance SYSCOHADA n'est devinée ; le modèle de mapping doit être validé.",
    ]
    rapport = {
        "source": "Sage 100 Comptabilité (.MAE)",
        "mode": "PREVISUALISATION_LECTURE_SEULE",
        "dossier": str(racine),
        "fichiers": {},
        "comptes": {"nombre": 0, "par_code": {}},
        "journaux": {"nombre": 0, "codes": []},
        "periodes_journaux": {"nombre": 0, "exemples": []},
        "sections_analytiques": {"nombre": 0, "par_code": {}},
        "repartitions_analytiques": {"nombre": 0},
        "mouvements": {
            "nombre": 0,
            "par_type_an": {},
            "avec_lien_historique": 0,
            "exemples_liens": [],
        },
        "mouvements_analytiques": {
            "nombre": 0,
            "ecritures_avec_analytique": 0,
            "ecritures_sans_analytique": 0,
            "par_plan": [],
        },
        "soldes": {"nombre": 0, "par_compte": [], "date_arret": None},
        "rapprochement_immobilisations": {
            "effectue": False,
            "comptes_sources": [],
            "comptes_absents_mae": [],
            "sections_sources": [],
            "sections_absentes_mae": [],
            "sections_ambigues": [],
            "valeurs_brutes_vs_soldes_nets": [],
        },
        "erreurs": erreurs,
        "avertissements": avertissements,
        "controle_source_ok": False,
        "import_erp_autorise": False,
        "statut": "SOURCE_MAE_A_CORRIGER",
    }
    if not racine.is_dir():
        erreurs.append(f"Le dossier d'export n'existe pas ou n'est pas un répertoire : {racine}")
        return rapport

    tables = {}
    for nom, colonnes_requises in FICHIERS_MAE_REQUIS.items():
        chemin = racine / nom
        if not chemin.is_file():
            erreurs.append(f"Fichier requis absent : {nom}.")
            continue
        try:
            entetes, lignes, delimiteur, encodage = _lire_csv(chemin, separateur)
        except (OSError, ErreurExportCSV) as exc:
            erreurs.append(f"{nom} : {exc}")
            continue
        manquantes = [colonne for colonne in colonnes_requises if colonne not in entetes]
        if manquantes:
            erreurs.append(f"{nom} : colonnes requises absentes : {', '.join(manquantes)}.")
            continue
        tables[nom] = lignes
        rapport["fichiers"][nom] = {
            "lignes": len(lignes),
            "separateur": "TAB" if delimiteur == "\t" else delimiteur,
            "encodage": encodage,
        }

    comptes = tables.get("02_comptes_generaux.csv", [])
    journaux = tables.get("03_journaux.csv", [])
    sections = tables.get("04_sections_analytiques.csv", [])
    repartitions = tables.get("05_repartitions_analytiques.csv", [])
    mouvements = tables.get("06_mouvements_comptes_2_28.csv", [])
    mouvements_analytiques = tables.get("09_mouvements_analytiques.csv", [])
    soldes = tables.get("07_soldes_comptes_2_28.csv", [])

    comptes_par_code = {}
    doublons_comptes = []
    for index, ligne in enumerate(comptes, start=2):
        code = _cle(ligne.get("CG_Num", ""))
        if not code:
            erreurs.append(f"02_comptes_generaux.csv ligne {index} : CG_Num vide.")
            continue
        if code in comptes_par_code:
            doublons_comptes.append(code)
        else:
            comptes_par_code[code] = ligne
        type_compte = _entier(ligne.get("CG_Type", ""), "CG_Type", erreurs, index)
        nature = _entier(ligne.get("N_Nature", ""), "N_Nature", erreurs, index)
        if type_compte not in (0, 1):
            erreurs.append(f"02_comptes_generaux.csv ligne {index} : CG_Type doit valoir 0 ou 1.")
        if nature is not None and not 0 <= nature <= 14:
            erreurs.append(f"02_comptes_generaux.csv ligne {index} : N_Nature hors domaine 0 à 14.")
    if doublons_comptes:
        erreurs.append("02_comptes_generaux.csv : CG_Num dupliqués : " + ", ".join(sorted(set(doublons_comptes))[:10]) + ".")
    rapport["comptes"] = {
        "nombre": len(comptes_par_code),
        "par_code": {
            code: {
                "intitule": ligne.get("CG_Intitule", ""),
                "type": _entier(ligne.get("CG_Type", ""), "CG_Type", [], 0),
                "nature": _entier(ligne.get("N_Nature", ""), "N_Nature", [], 0),
            }
            for code, ligne in sorted(comptes_par_code.items())
        },
    }

    journaux_par_code = {}
    doublons_journaux = []
    for ligne in journaux:
        code = _cle(ligne.get("JO_Num", ""))
        if not code:
            erreurs.append("03_journaux.csv : JO_Num vide.")
        elif code in journaux_par_code:
            doublons_journaux.append(code)
        else:
            journaux_par_code[code] = ligne
    if doublons_journaux:
        erreurs.append("03_journaux.csv : JO_Num dupliqués : " + ", ".join(sorted(set(doublons_journaux))[:10]) + ".")
    rapport["journaux"] = {
        "nombre": len(journaux_par_code),
        "codes": sorted(journaux_par_code),
    }

    # Sage exige que chaque couple (JO_Num, JM_Date) d'une écriture existe
    # dans F_JMOUV. Le jeu 08 exporte ces périodes ; le contrôler évite de
    # valider un mouvement rattaché à un journal/période orphelin.
    periodes_journaux = {}
    for index, ligne in enumerate(tables.get("08_mouvements_journaux.csv", []), start=2):
        journal = _cle(ligne.get("JO_Num", ""))
        periode = _date(ligne.get("JM_Date", ""))
        if not journal:
            erreurs.append(f"08_mouvements_journaux.csv ligne {index} : JO_Num vide.")
        elif journal not in journaux_par_code:
            erreurs.append(f"08_mouvements_journaux.csv ligne {index} : journal inconnu {journal!r}.")
        if periode is None:
            erreurs.append(f"08_mouvements_journaux.csv ligne {index} : JM_Date invalide.")
        elif periode.day != 1:
            erreurs.append(f"08_mouvements_journaux.csv ligne {index} : JM_Date doit désigner le premier jour du mois.")

        cloture = _entier(ligne.get("JM_Cloture", ""), "JM_Cloture", erreurs, index)
        impression = _entier(ligne.get("JM_Impression", ""), "JM_Impression", erreurs, index)
        if cloture not in (0, 1, 2):
            erreurs.append(f"08_mouvements_journaux.csv ligne {index} : JM_Cloture hors domaine 0 à 2.")
        if impression not in (0, 1, 2):
            erreurs.append(f"08_mouvements_journaux.csv ligne {index} : JM_Impression hors domaine 0 à 2.")

        if not journal or periode is None or periode.day != 1:
            continue
        cle = (journal, periode.isoformat())
        if cle in periodes_journaux:
            erreurs.append(
                f"08_mouvements_journaux.csv ligne {index} : couple JO_Num/JM_Date dupliqué "
                f"{journal}/{periode.isoformat()}."
            )
            continue
        periodes_journaux[cle] = {"cloture": cloture, "impression": impression}

    rapport["periodes_journaux"] = {
        "nombre": len(periodes_journaux),
        "exemples": [
            {"journal": journal, "periode": periode, **etat}
            for (journal, periode), etat in sorted(periodes_journaux.items())[:25]
        ],
    }

    sections_par_cle = {}
    sections_par_code = defaultdict(list)
    doublons_sections = []
    for index, ligne in enumerate(sections, start=2):
        plan = _entier(ligne.get("N_Analytique", ""), "N_Analytique", erreurs, index)
        code = _cle(ligne.get("CA_Num", ""))
        cle = (plan, code)
        if plan is None or plan <= 0 or not code:
            erreurs.append(f"04_sections_analytiques.csv ligne {index} : plan ou CA_Num invalide.")
            continue
        if cle in sections_par_cle:
            doublons_sections.append(f"{plan}/{code}")
        else:
            sections_par_cle[cle] = ligne
        sections_par_code[code].append(plan)
        type_section = _entier(ligne.get("CA_Type", ""), "CA_Type", erreurs, index)
        if type_section not in (0, 1):
            erreurs.append(f"04_sections_analytiques.csv ligne {index} : CA_Type doit valoir 0 ou 1.")
    if doublons_sections:
        erreurs.append("04_sections_analytiques.csv : couples plan/section dupliqués : " + ", ".join(sorted(set(doublons_sections))[:10]) + ".")
    rapport["sections_analytiques"] = {
        "nombre": len(sections_par_cle),
        "par_code": {
            code: sorted(plans)
            for code, plans in sorted(sections_par_code.items())
        },
    }

    repartitions_vues = set()
    for index, ligne in enumerate(repartitions, start=2):
        compte = _cle(ligne.get("CG_Num", ""))
        plan = _entier(ligne.get("N_Analytique", ""), "N_Analytique", erreurs, index)
        section = _cle(ligne.get("CA_Num", ""))
        cle = (compte, plan, section)
        if cle in repartitions_vues:
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : répartition dupliquée {compte}/{plan}/{section}.")
        repartitions_vues.add(cle)
        if compte not in comptes_par_code:
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : compte inconnu {compte!r}.")
        if (plan, section) not in sections_par_cle:
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : section inconnue {plan}/{section}.")
        compte_info = comptes_par_code.get(compte)
        if compte_info is not None and _entier(compte_info.get("CG_Type", ""), "CG_Type", [], index) != 0:
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : le compte {compte} est de type Total, non imputable.")
        type_repartition = _entier(ligne.get("CG_ATRepart", ""), "CG_ATRepart", erreurs, index)
        try:
            valeur = _decimaliser(ligne.get("CG_AVRepart", ""))
        except ValueError as exc:
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : {exc}.")
            continue
        if type_repartition not in (0, 1, 2):
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : CG_ATRepart doit valoir 0, 1 ou 2.")
        elif type_repartition == 1 and valeur != 0:
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : une répartition équilibre exige CG_AVRepart=0.")
        elif type_repartition in (0, 2) and valeur <= 0:
            erreurs.append(f"05_repartitions_analytiques.csv ligne {index} : CG_AVRepart doit être positif pour ce type.")
    rapport["repartitions_analytiques"] = {"nombre": len(repartitions_vues)}

    soldes_calcules = defaultdict(lambda: {
        "nombre_lignes": 0,
        "total_debit": Decimal("0"),
        "total_credit": Decimal("0"),
    })
    numeros_ecriture = set()
    mouvements_par_no = {}
    liens = []
    types_an = Counter()
    dates_mouvements = []
    for index, ligne in enumerate(mouvements, start=2):
        compte = _cle(ligne.get("CG_Num", ""))
        journal = _cle(ligne.get("JO_Num", ""))
        numero = (ligne.get("EC_No", "") or "").strip()
        if not compte.startswith("2"):
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : compte hors classe 2 ({compte!r}).")
        compte_info = comptes_par_code.get(compte)
        if compte_info is None:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : compte inconnu {compte!r}.")
        elif _entier(compte_info.get("CG_Type", ""), "CG_Type", [], index) != 0:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : le compte {compte} est de type Total, non imputable.")
        if journal not in journaux_par_code:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : journal inconnu {journal!r}.")
        if not numero:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : EC_No vide.")
        elif numero in numeros_ecriture:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : EC_No dupliqué {numero}.")
        numeros_ecriture.add(numero)

        periode = _date(ligne.get("JM_Date", ""))
        jour = _entier(ligne.get("EC_Jour", ""), "EC_Jour", erreurs, index)
        if periode is None:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : JM_Date invalide.")
        elif periode.day != 1:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : JM_Date doit désigner le premier jour du mois.")
        elif (journal, periode.isoformat()) not in periodes_journaux:
            erreurs.append(
                f"06_mouvements_comptes_2_28.csv ligne {index} : couple journal/période absent de "
                f"F_JMOUV ({journal}/{periode.isoformat()})."
            )
        if periode is not None and jour is not None:
            import calendar
            if not 1 <= jour <= calendar.monthrange(periode.year, periode.month)[1]:
                erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : EC_Jour hors du mois.")
            else:
                dates_mouvements.append(date(periode.year, periode.month, jour))

        sens = _entier(ligne.get("EC_Sens", ""), "EC_Sens", erreurs, index)
        ctype = _entier(ligne.get("EC_CType", ""), "EC_CType", erreurs, index)
        type_an = _entier(ligne.get("EC_ANType", ""), "EC_ANType", erreurs, index, defaut=0)
        if sens not in (0, 1):
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : EC_Sens doit valoir 0 (débit) ou 1 (crédit).")
        if ctype not in (0, 1):
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : EC_CType doit valoir 0 ou 1.")
        if type_an not in (0, 1, 2, 3, 4):
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : EC_ANType hors domaine 0 à 4.")
        try:
            montant = _decimaliser(ligne.get("EC_Montant", ""))
        except ValueError as exc:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : {exc}.")
            continue
        if numero:
            mouvements_par_no.setdefault(numero, {
                "compte": compte,
                "journal": journal,
                "periode": periode,
                "sens": sens,
                "montant": montant,
                "ctype": ctype,
                "type_an": type_an,
            })
        if montant < 0:
            erreurs.append(f"06_mouvements_comptes_2_28.csv ligne {index} : EC_Montant négatif.")
        if sens in (0, 1) and ctype in (0, 1) and compte:
            total = soldes_calcules[(compte, ctype)]
            total["nombre_lignes"] += 1
            if sens == 0:
                total["total_debit"] += montant
            else:
                total["total_credit"] += montant
        types_an[str(type_an)] += 1
        lien = (ligne.get("EC_NoLink", "") or "").strip()
        if lien and lien not in ("0", "0.0"):
            liens.append({"ec_no": numero, "ec_no_link": lien, "compte": compte})

    rapport["mouvements"] = {
        "nombre": len(mouvements),
        "par_type_an": dict(sorted(types_an.items())),
        "avec_lien_historique": len(liens),
        "exemples_liens": liens[:25],
        "date_min": min(dates_mouvements).isoformat() if dates_mouvements else None,
        "date_max": max(dates_mouvements).isoformat() if dates_mouvements else None,
    }


    # F_ECRITUREA : conserver les imputations réellement saisies, par écriture
    # et par plan. Une écriture sans analytique n'est pas automatiquement
    # fautive : le paramétrage Sage peut réserver l'analytique à certains comptes.
    lignes_analytiques_vues = set()
    ecritures_avec_analytique = set()
    totaux_analytiques = defaultdict(lambda: {
        "nombre_lignes": 0,
        "sections": set(),
        "montant": Decimal("0"),
        "quantite": Decimal("0"),
    })
    for index, ligne in enumerate(mouvements_analytiques, start=2):
        ec_no = (ligne.get("EC_No", "") or "").strip()
        mouvement = mouvements_par_no.get(ec_no)
        if not ec_no:
            erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : EC_No vide.")
        elif mouvement is None:
            erreurs.append(
                f"09_mouvements_analytiques.csv ligne {index} : EC_No absent des mouvements de classe 2 ({ec_no})."
            )

        compte = _cle(ligne.get("CG_Num", ""))
        journal = _cle(ligne.get("JO_Num", ""))
        periode = _date(ligne.get("JM_Date", ""))
        if mouvement is not None:
            if compte != mouvement["compte"]:
                erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : CG_Num ne correspond pas à EC_No {ec_no}.")
            if journal != mouvement["journal"]:
                erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : JO_Num ne correspond pas à EC_No {ec_no}.")
            if periode != mouvement["periode"]:
                erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : JM_Date ne correspond pas à EC_No {ec_no}.")
            sens_ligne = _entier(ligne.get("EC_Sens", ""), "EC_Sens analytique", erreurs, index)
            ctype_ligne = _entier(ligne.get("EC_CType", ""), "EC_CType analytique", erreurs, index)
            type_an_ligne = _entier(ligne.get("EC_ANType", ""), "EC_ANType analytique", erreurs, index)
            if sens_ligne != mouvement["sens"] or ctype_ligne != mouvement["ctype"] or type_an_ligne != mouvement["type_an"]:
                erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : métadonnées comptables incohérentes pour EC_No {ec_no}.")
            try:
                montant_comptable = _decimaliser(ligne.get("EC_Montant", ""))
            except ValueError as exc:
                erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : EC_Montant invalide : {exc}.")
            else:
                if not _montants_equivalents(montant_comptable, mouvement["montant"]):
                    erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : EC_Montant ne correspond pas à EC_No {ec_no}.")

        plan = _entier(ligne.get("N_Analytique", ""), "N_Analytique", erreurs, index)
        numero_ligne = _entier(ligne.get("EA_Ligne", ""), "EA_Ligne", erreurs, index)
        section = _cle(ligne.get("CA_Num", ""))
        if plan is None or not 1 <= plan <= 10:
            erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : N_Analytique doit être compris entre 1 et 10.")
        if numero_ligne is None or numero_ligne <= 0:
            erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : EA_Ligne doit être strictement positif.")
        if not section or len(section) > 13:
            erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : CA_Num vide ou supérieur à 13 caractères.")
        section_info = sections_par_cle.get((plan, section))
        if plan is not None and section and section_info is None:
            erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : section inconnue {plan}/{section}.")
        elif section_info is not None:
            type_section = _entier(section_info.get("CA_Type", ""), "CA_Type", [], index)
            if type_section != 0:
                erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : section {plan}/{section} non imputable (CA_Type différent de 0).")

        cle_ligne = (ec_no, plan, numero_ligne)
        if cle_ligne in lignes_analytiques_vues:
            erreurs.append(
                f"09_mouvements_analytiques.csv ligne {index} : clé EC_No/N_Analytique/EA_Ligne dupliquée {cle_ligne}."
            )
        lignes_analytiques_vues.add(cle_ligne)

        try:
            montant_analytique = _decimaliser(ligne.get("EA_Montant", ""))
            quantite_analytique = _decimaliser(ligne.get("EA_Quantite", ""))
        except ValueError as exc:
            erreurs.append(f"09_mouvements_analytiques.csv ligne {index} : montant ou quantité invalide : {exc}.")
            continue
        if mouvement is not None and plan is not None and 1 <= plan <= 10:
            ecritures_avec_analytique.add(ec_no)
            total = totaux_analytiques[plan]
            total["nombre_lignes"] += 1
            if section:
                total["sections"].add(section)
            total["montant"] += montant_analytique
            total["quantite"] += quantite_analytique

    rapport["mouvements_analytiques"] = {
        "nombre": len(mouvements_analytiques),
        "ecritures_avec_analytique": len(ecritures_avec_analytique),
        "ecritures_sans_analytique": len(set(mouvements_par_no) - ecritures_avec_analytique),
        "par_plan": [
            {
                "plan": plan,
                "nombre_lignes": total["nombre_lignes"],
                "sections": sorted(total["sections"]),
                "total_montant": str(total["montant"]),
                "total_quantite": str(total["quantite"]),
            }
            for plan, total in sorted(totaux_analytiques.items())
        ],
    }

    soldes_fournis = {}
    dates_arret = set()
    for index, ligne in enumerate(soldes, start=2):
        compte = _cle(ligne.get("CG_Num", ""))
        ctype = _entier(ligne.get("EC_CType", ""), "EC_CType", erreurs, index)
        cle = (compte, ctype)
        if ctype not in (0, 1):
            erreurs.append(f"07_soldes_comptes_2_28.csv ligne {index} : EC_CType doit valoir 0 ou 1.")
        if cle in soldes_fournis:
            erreurs.append(f"07_soldes_comptes_2_28.csv ligne {index} : solde dupliqué {compte}/{ctype}.")
            continue
        try:
            nombre = _entier(ligne.get("nombre_lignes", ""), "nombre_lignes", erreurs, index)
            debit = _decimaliser(ligne.get("total_debit", ""))
            credit = _decimaliser(ligne.get("total_credit", ""))
            net = _decimaliser(ligne.get("solde_debit_moins_credit", ""))
        except ValueError as exc:
            erreurs.append(f"07_soldes_comptes_2_28.csv ligne {index} : {exc}.")
            continue
        date_arret_texte = (ligne.get("date_arret", "") or "").strip()
        date_arret = _date(date_arret_texte)
        if date_arret_texte and date_arret is None:
            erreurs.append(f"07_soldes_comptes_2_28.csv ligne {index} : date_arret invalide.")
        if nombre is None or nombre < 0:
            erreurs.append(f"07_soldes_comptes_2_28.csv ligne {index} : nombre_lignes doit être positif ou nul.")
        dates_arret.add(date_arret.isoformat() if date_arret else "")
        soldes_fournis[cle] = {
            "nombre_lignes": nombre,
            "total_debit": debit,
            "total_credit": credit,
            "solde_debit_moins_credit": net,
            "date_arret": date_arret.isoformat() if date_arret else None,
        }
        if compte not in comptes_par_code:
            erreurs.append(f"07_soldes_comptes_2_28.csv ligne {index} : compte inconnu {compte!r}.")

    if len(dates_arret) > 1:
        erreurs.append("07_soldes_comptes_2_28.csv : les dates d'arrêt ne sont pas identiques.")
    date_arret = next(iter(dates_arret), "")
    rapport["soldes"]["date_arret"] = date_arret or None

    cles_calcules = set(soldes_calcules)
    cles_fournies = set(soldes_fournis)
    for cle in sorted(cles_calcules - cles_fournies):
        erreurs.append(f"07_soldes_comptes_2_28.csv : solde absent pour {cle[0]}/EC_CType={cle[1]}.")
    for cle in sorted(cles_fournies - cles_calcules):
        erreurs.append(f"07_soldes_comptes_2_28.csv : solde sans mouvements pour {cle[0]}/EC_CType={cle[1]}.")
    for cle in sorted(cles_calcules & cles_fournies):
        calcule = soldes_calcules[cle]
        fourni = soldes_fournis[cle]
        net = calcule["total_debit"] - calcule["total_credit"]
        if (
            calcule["nombre_lignes"] != fourni["nombre_lignes"]
            or not _montants_equivalents(calcule["total_debit"], fourni["total_debit"])
            or not _montants_equivalents(calcule["total_credit"], fourni["total_credit"])
            or not _montants_equivalents(net, fourni["solde_debit_moins_credit"])
        ):
            erreurs.append(f"07_soldes_comptes_2_28.csv : total incohérent pour {cle[0]}/EC_CType={cle[1]}.")
    if date_arret:
        limite = _date(date_arret)
        if limite and any(jour > limite for jour in dates_mouvements):
            erreurs.append("06_mouvements_comptes_2_28.csv : une écriture dépasse la date d'arrêt du résumé.")

    soldes_lignes = []
    for cle, total in sorted(soldes_calcules.items()):
        soldes_lignes.append({
            "compte": cle[0],
            "ec_ctype": cle[1],
            "nombre_lignes": total["nombre_lignes"],
            "total_debit": str(total["total_debit"]),
            "total_credit": str(total["total_credit"]),
            "solde_debit_moins_credit": str(total["total_debit"] - total["total_credit"]),
        })
    rapport["soldes"] = {
        "nombre": len(soldes_calcules),
        "par_compte": soldes_lignes,
        "date_arret": date_arret or None,
    }

    if rapport_immobilisations is not None:
        if not isinstance(rapport_immobilisations, dict) or not rapport_immobilisations.get("controle_source_ok"):
            erreurs.append("Le rapport .IMO fourni n'est pas une source contrôlée.")
        else:
            comptes_sources = sorted({_cle(code) for code in rapport_immobilisations.get("comptes_sources", []) if _cle(code)})
            absents = [code for code in comptes_sources if code not in comptes_par_code]
            if absents:
                erreurs.append("Comptes .IMO absents du plan .MAE : " + ", ".join(absents[:20]) + ".")
            comptes_non_imputables = [
                code for code in comptes_sources
                if code in comptes_par_code
                and _entier(comptes_par_code[code].get("CG_Type", ""), "CG_Type", [], 0) != 0
            ]
            if comptes_non_imputables:
                erreurs.append(
                    "Comptes .IMO de type Total, non imputables : "
                    + ", ".join(comptes_non_imputables[:20]) + "."
                )
            sections_sources = sorted({_cle(code) for code in rapport_immobilisations.get("sections_analytiques_sources", []) if _cle(code)})
            sections_par_plan_sources = rapport_immobilisations.get("sections_analytiques_par_plan") or []
            sections_absentes = []
            sections_ambigues = []
            if sections_par_plan_sources:
                for source in sections_par_plan_sources:
                    plan = _entier(str(source.get("N_Analytique", "")), "N_Analytique .IMO", erreurs, 0)
                    code = _cle(source.get("CA_Num", ""))
                    if plan is None or plan <= 0 or not code:
                        erreurs.append("Le rapport .IMO contient une paire plan/section analytique invalide.")
                    elif (plan, code) not in sections_par_cle:
                        sections_absentes.append(f"{plan}/{code}")
            else:
                # Compatibilité avec les anciens rapports .IMO qui ne conservaient que CA_Num.
                sections_absentes = [code for code in sections_sources if code not in sections_par_code]
                sections_ambigues = [
                    {"code": code, "plans": sorted(set(sections_par_code[code]))}
                    for code in sections_sources
                    if len(set(sections_par_code[code])) > 1
                ]
            if sections_absentes:
                erreurs.append("Sections .IMO absentes du plan analytique .MAE : " + ", ".join(sections_absentes[:20]) + ".")
            if sections_ambigues:
                avertissements.append("Ancien rapport .IMO sans numéro de plan : certaines sections sont ambiguës entre plusieurs plans .MAE.")
            soldes_par_compte = defaultdict(list)
            for solde in soldes_lignes:
                soldes_par_compte[solde["compte"]].append(solde)
            comparaisons = []
            for code, valeurs in sorted(rapport_immobilisations.get("valeur_origine_par_compte_immo", {}).items()):
                brut = _decimaliser(str(valeurs.get("valeur_origine_fcfa", "0")))
                comparaisons.append({
                    "compte": _cle(code),
                    "immobilisations": valeurs.get("immobilisations", 0),
                    "valeur_origine_imo": str(brut),
                    "soldes_mae_par_type": soldes_par_compte.get(_cle(code), []),
                    "ecart_indicatif_non_conclusif": (
                        str(Decimal(soldes_par_compte[_cle(code)][0]["solde_debit_moins_credit"]) - brut)
                        if len(soldes_par_compte.get(_cle(code), [])) == 1 else None
                    ),
                })
            rapport["rapprochement_immobilisations"] = {
                "effectue": True,
                "comptes_sources": comptes_sources,
                "comptes_absents_mae": absents,
                "comptes_non_imputables": comptes_non_imputables,
                "sections_sources": sections_sources,
                "sections_absentes_mae": sections_absentes,
                "sections_ambigues": sections_ambigues,
                "valeurs_brutes_vs_soldes_nets": comparaisons,
            }

    rapport["controle_source_ok"] = not erreurs
    rapport["statut"] = (
        "SOURCE_MAE_CONTROLEE_RAPPROCHEMENT_2_28_A_VALIDER"
        if not erreurs else "SOURCE_MAE_A_CORRIGER"
    )
    rapport["import_erp_autorise"] = False
    return rapport


def _role_source_compte(code: str) -> str:
    """Propose seulement la nature de la racine Sage ; le rôle reste à valider."""
    if code.startswith("28"):
        return "AMORTISSEMENT"
    if code.startswith("29"):
        return "DEPRECIATION"
    return "IMMOBILISATION"


def generer_modele_mapping_comptes(rapport: dict) -> list[dict]:
    """Construit un modèle vide sans jamais inventer une cible SYSCOHADA."""
    rapprochement = rapport.get("rapprochement_immobilisations", {})
    comptes = rapport.get("comptes", {}).get("par_code", {})
    codes = {
        code for code, source in comptes.items()
        if _cle(code).startswith("2") and source.get("type") == 0
    }
    codes.update(_cle(code) for code in rapprochement.get("comptes_sources", []) if _cle(code))
    lignes = []
    for code in sorted(codes):
        source = comptes.get(code, {})
        lignes.append({
            "compte_source_sage": code,
            "intitule_source": source.get("intitule", ""),
            "type_source": source.get("type", ""),
            "nature_source": source.get("nature", ""),
            "role_source_suggere": _role_source_compte(code),
            "compte_erp_cible": "",
            "role_comptable_a_valider": "",
            "validation": "A_VALIDER",
        })
    return lignes


def valider_mapping_comptes(
    rapport: dict,
    lignes_mapping: list[dict],
    comptes_erp: list[dict],
) -> dict:
    """Contrôle un mapping explicitement rempli contre le plan comptable ERP.

    Les regroupements plusieurs-vers-un sont permis mais signalés. Les soldes
    restent ventilés par EC_CType afin de ne pas mélanger les centralisations.
    Cette validation ne crée aucune fiche ni écriture.
    """
    erreurs = []
    avertissements = []
    if not rapport.get("controle_source_ok"):
        erreurs.append("Le contrôle de la source .MAE doit être valide avant le mapping.")

    comptes_source = rapport.get("comptes", {}).get("par_code", {})
    rapprochement = rapport.get("rapprochement_immobilisations", {})
    codes_sources = {
        _cle(code) for code, info in comptes_source.items()
        if _cle(code).startswith("2") and info.get("type") == 0
    }
    codes_sources.update(
        _cle(code) for code in rapprochement.get("comptes_sources", []) if _cle(code)
    )
    if not codes_sources:
        erreurs.append("Aucun compte de classe 2 à mapper n'a été trouvé dans la source .MAE.")

    comptes_cibles = {}
    for compte in comptes_erp:
        numero = _cle(compte.get("numero", ""))
        if numero:
            comptes_cibles[numero] = {
                "intitule": compte.get("intitule", ""),
                "actif": bool(compte.get("actif", False)),
            }

    mappings_valides = {}
    sources_vues = set()
    for index, ligne in enumerate(lignes_mapping, start=2):
        source = _cle(ligne.get("compte_source_sage", ""))
        cible = _cle(ligne.get("compte_erp_cible", ""))
        role = _cle(ligne.get("role_comptable_a_valider", ""))
        erreurs_ligne = []

        if not source:
            erreurs_ligne.append(f"Mapping ligne {index} : compte_source_sage vide.")
        elif source in sources_vues:
            erreurs_ligne.append(f"Mapping ligne {index} : compte source dupliqué {source}.")
        else:
            sources_vues.add(source)

        if source and source not in codes_sources:
            erreurs_ligne.append(f"Mapping ligne {index} : compte source inconnu {source}.")
        elif source:
            if not source.isdigit() or not source.startswith("2"):
                erreurs_ligne.append(f"Mapping ligne {index} : {source} n'est pas un compte numérique de classe 2.")
            info_source = comptes_source.get(source, {})
            if info_source and info_source.get("type") != 0:
                erreurs_ligne.append(f"Mapping ligne {index} : le compte Sage {source} est de type Total, non imputable.")

            role_attendu = _role_source_compte(source)
            if role not in ("IMMOBILISATION", "AMORTISSEMENT", "DEPRECIATION"):
                erreurs_ligne.append(
                    f"Mapping ligne {index} : indiquez un rôle explicite parmi IMMOBILISATION, AMORTISSEMENT, DEPRECIATION."
                )
            elif role != role_attendu:
                erreurs_ligne.append(
                    f"Mapping ligne {index} : rôle {role} incompatible avec {source}; rôle source attendu {role_attendu}."
                )

        if not cible:
            erreurs_ligne.append(f"Mapping ligne {index} : compte_erp_cible vide.")
        else:
            info_cible = comptes_cibles.get(cible)
            if info_cible is None:
                erreurs_ligne.append(f"Mapping ligne {index} : compte ERP cible inexistant {cible}.")
            else:
                if not info_cible["actif"]:
                    erreurs_ligne.append(f"Mapping ligne {index} : compte ERP cible inactif {cible}.")
                if not cible.isdigit() or not cible.startswith("2"):
                    erreurs_ligne.append(f"Mapping ligne {index} : la cible {cible} doit appartenir à la classe 2.")
                elif role == "AMORTISSEMENT" and not cible.startswith("28"):
                    erreurs_ligne.append(f"Mapping ligne {index} : une cible d'amortissement doit commencer par 28 ({cible}).")
                elif role == "DEPRECIATION" and not cible.startswith("29"):
                    erreurs_ligne.append(f"Mapping ligne {index} : une cible de dépréciation doit commencer par 29 ({cible}).")
                elif role == "IMMOBILISATION" and cible.startswith(("28", "29")):
                    erreurs_ligne.append(f"Mapping ligne {index} : une immobilisation ne peut pas cibler un compte 28 ou 29 ({cible}).")

        erreurs.extend(erreurs_ligne)
        if source and cible and not erreurs_ligne:
            mappings_valides[source] = cible

    for source in sorted(codes_sources - sources_vues):
        erreurs.append(f"Mapping absent pour le compte Sage {source}.")

    sources_par_cible = defaultdict(list)
    for source, cible in mappings_valides.items():
        sources_par_cible[cible].append(source)
    for cible, sources in sorted(sources_par_cible.items()):
        if len(sources) > 1:
            avertissements.append(
                f"Regroupement explicite de plusieurs comptes Sage vers {cible} : {', '.join(sorted(sources))}; "
                "confirmer ce regroupement avec le responsable comptable."
            )

    soldes_agreges = {}
    for solde in rapport.get("soldes", {}).get("par_compte", []):
        source = _cle(solde.get("compte", ""))
        cible = mappings_valides.get(source)
        if not cible:
            continue
        try:
            ec_ctype = int(solde.get("ec_ctype", 0))
            debit = _decimaliser(str(solde.get("total_debit", "0")))
            credit = _decimaliser(str(solde.get("total_credit", "0")))
        except (TypeError, ValueError):
            erreurs.append(f"Solde source illisible pour le compte {source}.")
            continue
        cle = (cible, ec_ctype)
        total = soldes_agreges.setdefault(cle, {
            "comptes_sources": [],
            "total_debit": Decimal("0"),
            "total_credit": Decimal("0"),
        })
        total["comptes_sources"].append(source)
        total["total_debit"] += debit
        total["total_credit"] += credit

    soldes_par_cible = []
    for (cible, ec_ctype), total in sorted(soldes_agreges.items()):
        soldes_par_cible.append({
            "compte_erp_cible": cible,
            "ec_ctype": ec_ctype,
            "comptes_sources": sorted(set(total["comptes_sources"])),
            "total_debit": str(total["total_debit"]),
            "total_credit": str(total["total_credit"]),
            "solde_debit_moins_credit": str(total["total_debit"] - total["total_credit"]),
        })

    mapping_valide = not erreurs
    return {
        "statut": (
            "MAPPING_VALIDE_RAPPROCHEMENT_ERP_A_FAIRE"
            if mapping_valide else "MAPPING_A_CORRIGER"
        ),
        "mapping_valide": mapping_valide,
        "nombre_comptes_source": len(codes_sources),
        "nombre_comptes_mappes": len(mappings_valides),
        "nombre_comptes_cibles": len({cible for cible in mappings_valides.values()}),
        "date_arret_source": rapport.get("soldes", {}).get("date_arret"),
        "soldes_par_compte_cible": soldes_par_cible,
        "avertissements": avertissements,
        "erreurs": erreurs,
        "import_erp_autorise": False,
    }

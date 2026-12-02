"""Audit en lecture seule des exports CSV Sage 100 Immobilisations (.IMO).

Ce module ne dépend pas de Django et ne touche à aucune base. Il vérifie les
fichiers issus de export_sage100_immobilisations_lecture_seule.sql avant toute
étude de correspondance ou reprise dans l'ERP.
"""
from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path


# FA_AEImmo est le compte de valeur d'immobilisation de la famille ;
# FA_Compte01/02 désignent notamment amortissement et dotation économiques.
COMPTES_FAMILLE = ("FA_AEImmo",) + tuple(f"FA_Compte{i:02d}" for i in range(1, 15))
COMPTES_IMMOBILISATION = tuple(f"IM_Compte{i:02d}" for i in range(1, 15))

# Fichiers indispensables au contrôle des identités, des plans, des mouvements
# historiques et des liens. Les autres jeux du script SQL restent exportés mais
# ne conditionnent pas ce premier audit.
FICHIERS_REQUIS = {
    "13_familles.csv": ("FA_CodeFamille",) + COMPTES_FAMILLE,
    "14_familles_amortissement.csv": ("FA_CodeFamille", "FM_TypeAmo", "FM_Annee", "FM_Taux"),
    "15_familles_analytique.csv": (
        "FA_CodeFamille", "FN_Indice", "N_Analytique", "CA_Num", "FN_TRepart", "FN_VRepart",
    ),
    "16_lieux.csv": ("LI_No",),
    "18_immobilisations.csv": (
        "IM_Code", "IM_Intitule", "FA_CodeFamille", "LI_No", "IM_ValAcq", "IM_CptImmo",
    ) + COMPTES_IMMOBILISATION,
    "20_documents.csv": ("IM_Code", "ME_Fichier"),
    "21_numeros_serie.csv": ("IM_Code", "IM_NoSerie"),
    "22_plans_amortissement.csv": ("IM_Code", "IA_TypeAmo", "IA_Annee", "IA_Taux"),
    "23_ventilations_analytiques.csv": (
        "IM_Code", "IL_indice", "N_Analytique", "CA_Num", "IL_TRepart", "IL_VRepart",
    ),
    "26_dotations.csv": (
        "IM_Code", "DO_TypeAmo", "DO_DebutExo", "DO_FinExo", "DO_Etat", "DO_EtatOrig", "DO_Dotation",
    ),
    "27_cessions.csv": ("IM_Code", "CE_Date", "CE_Vnc", "CE_MajCpta"),
    "28_historiques.csv": ("IM_Code", "IH_Date", "IH_Type", "IH_ValPrec", "IH_ValNouv", "IH_MajCpta"),
    "29_virements_poste.csv": ("IM_Code", "VP_Date", "VP_ImmoAnc", "VP_ImmoNouv", "VP_AmoAnc", "VP_AmoNouv"),
}

FICHIERS_LIES = (
    "20_documents.csv",
    "21_numeros_serie.csv",
    "22_plans_amortissement.csv",
    "23_ventilations_analytiques.csv",
    "26_dotations.csv",
    "27_cessions.csv",
    "28_historiques.csv",
    "29_virements_poste.csv",
)


class ErreurExportCSV(ValueError):
    """Un jeu de résultats CSV est illisible ou ne respecte pas son contrat."""


def empreinte_export_csv(dossier, noms_fichiers) -> str:
    """Empreinte SHA-256 déterministe des fichiers d'un export, y compris les absents.

    Le hachage porte sur les octets exacts (BOM, séparateur et encodage compris)
    afin qu'un rapport .MAE ne puisse pas être réutilisé après modification d'un
    CSV .IMO qui conserverait pourtant le même nombre de fiches et les mêmes comptes.
    """
    racine = Path(dossier).expanduser()
    empreinte = hashlib.sha256()
    for nom in sorted(set(noms_fichiers)):
        empreinte.update(nom.encode("utf-8"))
        empreinte.update(b"\\0")
        chemin = racine / nom
        if not chemin.is_file():
            empreinte.update(b"<ABSENT>")
        else:
            with chemin.open("rb") as flux:
                for bloc in iter(lambda: flux.read(1024 * 1024), b""):
                    empreinte.update(bloc)
        empreinte.update(b"\\0")
    return empreinte.hexdigest()


def _decoder(contenu: bytes) -> tuple[str, str]:
    for encodage in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return contenu.decode(encodage), encodage
        except UnicodeDecodeError:
            continue
    raise ErreurExportCSV("encodage non reconnu (UTF-8, UTF-16 ou Windows-1252 attendu)")


def _lire_csv(chemin: Path, separateur: str = "auto") -> tuple[list[str], list[dict[str, str]], str, str]:
    texte, encodage = _decoder(chemin.read_bytes())
    if not texte.strip():
        raise ErreurExportCSV("fichier vide, en-tête absent")

    if separateur == "auto":
        echantillon = "\n".join(texte.splitlines()[:25])
        try:
            dialecte = csv.Sniffer().sniff(echantillon, delimiters=",;\t")
            delimiteur = dialecte.delimiter
        except csv.Error:
            delimiteur = ","
    else:
        delimiteur = separateur

    lecteur = csv.DictReader(io.StringIO(texte), delimiter=delimiteur)
    if not lecteur.fieldnames:
        raise ErreurExportCSV("en-tête CSV absent")
    entetes = [str(nom or "").strip().lstrip("\ufeff") for nom in lecteur.fieldnames]
    if any(not nom for nom in entetes):
        raise ErreurExportCSV("une colonne possède un nom vide")
    doublons = [nom for nom, nombre in Counter(entetes).items() if nombre > 1]
    if doublons:
        raise ErreurExportCSV("colonnes dupliquées : " + ", ".join(sorted(doublons)))
    lecteur.fieldnames = entetes

    lignes = []
    for numero, ligne in enumerate(lecteur, start=2):
        extras = ligne.pop(None, None)
        if extras and any(str(valeur or "").strip() for valeur in extras):
            raise ErreurExportCSV(f"ligne {numero} : colonnes supplémentaires détectées")
        normalisee = {cle: str(valeur or "").strip() for cle, valeur in ligne.items() if cle is not None}
        if any(normalisee.values()):
            lignes.append(normalisee)
    return entetes, lignes, delimiteur, encodage


def _decimaliser(valeur: str) -> Decimal:
    texte = (valeur or "").strip().replace("\u00a0", "").replace(" ", "")
    if not texte:
        return Decimal("0")
    if "," in texte and "." in texte:
        if texte.rfind(",") > texte.rfind("."):
            texte = texte.replace(".", "").replace(",", ".")
        else:
            texte = texte.replace(",", "")
    elif "," in texte:
        texte = texte.replace(",", ".")
    try:
        nombre = Decimal(texte)
    except InvalidOperation as exc:
        raise ValueError(f"montant non numérique : {valeur!r}") from exc
    if not nombre.is_finite():
        raise ValueError(f"montant non fini : {valeur!r}")
    return nombre



def _repartir_valeur_origine(
    lignes: list[dict[str, str]],
    familles_par_code: dict[str, dict[str, str]] | None = None,
) -> dict:
    """Ventile les valeurs par compte individuel ; les comptes famille restent des candidats.

    Sage reprend les valeurs de famille par défaut dans la fiche immobilisation,
    mais autorise leur modification au niveau du bien. Si IM_CptImmo est vide,
    FA_AEImmo ne prouve donc pas le compte réellement affecté : il est présenté
    séparément pour validation humaine, sans être imputé au compte effectif.
    """
    familles_par_code = familles_par_code or {}
    total = Decimal("0")
    par_compte: dict[str, dict] = {}
    par_compte_famille_a_confirmer: dict[str, dict] = {}
    par_famille: dict[str, dict] = {}
    sans_compte = 0
    resolutions = {
        "compte_individuel_renseigne": 0,
        "compte_individuel_absent_avec_defaut_famille": 0,
        "compte_individuel_absent_sans_defaut_famille": 0,
        "exemples_a_confirmer": [],
        "exemples_sans_compte": [],
    }
    erreurs = []

    for numero_ligne, ligne in enumerate(lignes, start=2):
        try:
            montant = _decimaliser(ligne.get("IM_ValAcq", ""))
        except ValueError as exc:
            erreurs.append((numero_ligne, str(exc)))
            continue

        total += montant
        compte = ligne.get("IM_CptImmo", "").strip()
        famille = ligne.get("FA_CodeFamille", "").strip()
        if compte:
            groupe = par_compte.setdefault(
                compte, {"immobilisations": 0, "valeur_origine_fcfa": Decimal("0")}
            )
            groupe["immobilisations"] += 1
            groupe["valeur_origine_fcfa"] += montant
            resolutions["compte_individuel_renseigne"] += 1
        else:
            sans_compte += 1
            famille_info = familles_par_code.get(famille, {})
            compte_famille = famille_info.get("FA_AEImmo", "").strip()
            if compte_famille:
                groupe = par_compte_famille_a_confirmer.setdefault(
                    compte_famille,
                    {"immobilisations": 0, "valeur_origine_fcfa": Decimal("0")},
                )
                groupe["immobilisations"] += 1
                groupe["valeur_origine_fcfa"] += montant
                resolutions["compte_individuel_absent_avec_defaut_famille"] += 1
                if len(resolutions["exemples_a_confirmer"]) < 25:
                    resolutions["exemples_a_confirmer"].append({
                        "ligne": numero_ligne,
                        "immobilisation": ligne.get("IM_Code", "").strip(),
                        "famille": famille,
                        "compte_famille_propose": compte_famille,
                        "valeur_origine_fcfa": str(montant),
                    })
            else:
                resolutions["compte_individuel_absent_sans_defaut_famille"] += 1
                if len(resolutions["exemples_sans_compte"]) < 25:
                    resolutions["exemples_sans_compte"].append({
                        "ligne": numero_ligne,
                        "immobilisation": ligne.get("IM_Code", "").strip(),
                        "famille": famille,
                    })

        if famille:
            groupe = par_famille.setdefault(
                famille, {"immobilisations": 0, "valeur_origine_fcfa": Decimal("0")}
            )
            groupe["immobilisations"] += 1
            groupe["valeur_origine_fcfa"] += montant

    def serialiser(groupes):
        return {
            cle: {
                "immobilisations": valeurs["immobilisations"],
                "valeur_origine_fcfa": str(valeurs["valeur_origine_fcfa"]),
            }
            for cle, valeurs in sorted(groupes.items())
        }

    return {
        "total": total,
        "par_compte": serialiser(par_compte),
        "par_compte_famille_a_confirmer": serialiser(par_compte_famille_a_confirmer),
        "par_famille": serialiser(par_famille),
        "sans_compte": sans_compte,
        "resolutions": resolutions,
        "erreurs": erreurs,
    }

def _valeurs(lignes: list[dict[str, str]], champ: str) -> set[str]:
    return {ligne.get(champ, "").strip() for ligne in lignes if ligne.get(champ, "").strip()}


def _ajouter_orphelins(erreurs: list[str], nom: str, lignes: list[dict[str, str]],
                       codes_actifs: set[str], champ: str = "IM_Code") -> dict:
    orphelins = sorted({ligne.get(champ, "").strip() for ligne in lignes
                        if ligne.get(champ, "").strip() and ligne.get(champ, "").strip() not in codes_actifs})
    if orphelins:
        exemples = ", ".join(orphelins[:10])
        erreurs.append(f"{nom} : {len(orphelins)} référence(s) inconnue(s) ({exemples}).")
    return {"nombre": len(orphelins), "exemples": orphelins[:10]}


def auditer_dossier(dossier, separateur: str = "auto") -> dict:
    """Retourne un rapport source sans créer ni modifier de données ERP/Sage.

    Le séparateur accepte auto, virgule, point-virgule ou tabulation.
    """
    racine = Path(dossier).expanduser()
    erreurs: list[str] = []
    avertissements = [
        "Prévisualisation strictement en lecture seule : aucune base ni écriture comptable n'est modifiée.",
        "Les plans Sage restent distincts ; aucun plan économique, fiscal, natif ou IFRS n'est fusionné.",
        "La correspondance des comptes et journaux doit être validée avec la base comptable .MAE.",
        "Le rapprochement des soldes des comptes 2/28 est obligatoire avant toute reprise comptable.",
        "Le cumul DO_Dotation additionne plusieurs plans ; il ne constitue pas un total comptable comparable au grand livre.",
        "IM_CptImmo est le compte porté par la fiche immobilisation ; FA_AEImmo est le compte par défaut de la famille, modifiable au niveau du bien. Si IM_CptImmo est vide, FA_AEImmo est présenté comme candidat à confirmer, jamais affecté automatiquement.",
        "Le solde des comptes 2/28 doit être contrôlé séparément avec le grand livre .MAE.",
    ]
    rapport = {
        "source": "Sage 100 Immobilisations (.IMO)",
        "mode": "PREVISUALISATION_LECTURE_SEULE",
        "dossier": str(racine),
        "empreinte_export": empreinte_export_csv(
            racine, tuple(FICHIERS_REQUIS) + ("19_bloc_notes.csv",)
        ),
        "fichiers": {},
        "immobilisations": 0,
        "plans": {"lignes": 0, "types_distincts": [], "lignes_par_type": {}},
        "dotations": {"lignes": 0, "lignes_par_plan": {}},
        "mouvements": {"cessions": 0, "historiques": 0, "virements_poste": 0},
        "relations_orphelines": {},
        "comptes_sources": [],
        "sections_analytiques_sources": [],
        "sections_analytiques_par_plan": [],
        "valeur_origine_par_compte_immo": {},
        "valeur_origine_par_compte_famille_a_confirmer": {},
        "valeur_origine_par_famille": {},
        "resolution_comptes_immo": {},
        "immobilisations_sans_compte_immo": 0,
        "totaux_source_fcfa": {"valeur_origine_brute": "0", "dotations_tous_plans_brutes_non_comparables": "0"},
        "erreurs": erreurs,
        "avertissements": avertissements,
        "controle_source_ok": False,
        "import_erp_autorise": False,
        "statut": "SOURCE_A_CORRIGER",
    }

    if not racine.is_dir():
        erreurs.append(f"Le dossier d'export n'existe pas ou n'est pas un répertoire : {racine}")
        return rapport

    tables: dict[str, list[dict[str, str]]] = {}
    for nom, colonnes_requises in FICHIERS_REQUIS.items():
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

    actifs = tables.get("18_immobilisations.csv", [])
    rapport["immobilisations"] = len(actifs)
    codes_liste = [ligne.get("IM_Code", "").strip() for ligne in actifs]
    codes_vides = sum(not code for code in codes_liste)
    if codes_vides:
        erreurs.append(f"18_immobilisations.csv : {codes_vides} fiche(s) sans IM_Code.")
    doublons = sorted(code for code, nombre in Counter(code for code in codes_liste if code).items() if nombre > 1)
    if doublons:
        erreurs.append("18_immobilisations.csv : IM_Code dupliqués : " + ", ".join(doublons[:10]) + ".")
    if tables and not actifs:
        erreurs.append("18_immobilisations.csv : aucune immobilisation à contrôler.")
    codes_actifs = {code for code in codes_liste if code}

    familles_lignes = tables.get("13_familles.csv", [])
    familles = _valeurs(familles_lignes, "FA_CodeFamille")
    familles_par_code = {}
    doublons_familles = []
    for index, ligne in enumerate(familles_lignes, start=2):
        code_famille = ligne.get("FA_CodeFamille", "").strip()
        if not code_famille:
            erreurs.append(f"13_familles.csv ligne {index} : FA_CodeFamille vide.")
        elif code_famille in familles_par_code:
            doublons_familles.append(code_famille)
        else:
            familles_par_code[code_famille] = ligne
    if doublons_familles:
        erreurs.append(
            "13_familles.csv : FA_CodeFamille dupliqués : "
            + ", ".join(sorted(set(doublons_familles))[:10]) + "."
        )
        # Une famille dupliquée ne peut fournir aucun compte par défaut non ambigu.
        for code_famille in set(doublons_familles):
            familles_par_code.pop(code_famille, None)
    lieux = _valeurs(tables.get("16_lieux.csv", []), "LI_No")
    familles_absentes = set()
    lieux_absents = set()
    for ligne in actifs:
        code_famille = ligne.get("FA_CodeFamille", "").strip()
        numero_lieu = ligne.get("LI_No", "").strip()
        if code_famille and code_famille not in familles:
            familles_absentes.add(code_famille)
        if numero_lieu and numero_lieu not in lieux:
            lieux_absents.add(numero_lieu)
    familles_absentes = sorted(familles_absentes)
    lieux_absents = sorted(lieux_absents)
    if familles_absentes:
        erreurs.append(f"Immobilisations : familles inconnues ({len(familles_absentes)}) : "
                       + ", ".join(familles_absentes[:10]) + ".")
    if lieux_absents:
        erreurs.append(f"Immobilisations : lieux inconnus ({len(lieux_absents)}) : "
                       + ", ".join(lieux_absents[:10]) + ".")
    rapport["relations_orphelines"]["familles"] = {"nombre": len(familles_absentes), "exemples": familles_absentes[:10]}
    rapport["relations_orphelines"]["lieux"] = {"nombre": len(lieux_absents), "exemples": lieux_absents[:10]}

    for nom in ("14_familles_amortissement.csv", "15_familles_analytique.csv"):
        if nom in tables:
            rapport["relations_orphelines"][nom] = _ajouter_orphelins(
                erreurs, nom, tables[nom], familles, champ="FA_CodeFamille",
            )
    for nom in FICHIERS_LIES:
        if nom in tables:
            rapport["relations_orphelines"][nom] = _ajouter_orphelins(
                erreurs, nom, tables[nom], codes_actifs,
            )

    plans = tables.get("22_plans_amortissement.csv", [])
    types_plan = sorted(_valeurs(plans, "IA_TypeAmo"))
    par_type = Counter(ligne.get("IA_TypeAmo", "").strip() for ligne in plans if ligne.get("IA_TypeAmo", "").strip())
    plans_par_bien = Counter(ligne.get("IM_Code", "").strip() for ligne in plans if ligne.get("IM_Code", "").strip())
    rapport["plans"] = {
        "lignes": len(plans),
        "types_distincts": types_plan,
        "lignes_par_type": dict(sorted(par_type.items())),
        "maximum_lignes_par_bien": max(plans_par_bien.values(), default=0),
    }
    if len(types_plan) > 5:
        avertissements.append(f"{len(types_plan)} types de plans détectés ; vérifier le schéma source Sage avant mapping.")

    dotations = tables.get("26_dotations.csv", [])
    dotations_simulees = []
    par_plan = Counter()
    for index, ligne in enumerate(dotations, start=2):
        etat = ligne.get("DO_Etat", "").strip().removesuffix(".0")
        etat_orig = ligne.get("DO_EtatOrig", "").strip().removesuffix(".0")
        if etat == "20" or etat_orig == "20":
            dotations_simulees.append(index)
        type_plan = ligne.get("DO_TypeAmo", "").strip()
        if type_plan:
            par_plan[type_plan] += 1
    if dotations_simulees:
        erreurs.append(f"26_dotations.csv : {len(dotations_simulees)} dotation(s) simulée(s) (état 20) ; export à refaire.")
    rapport["dotations"] = {
        "lignes": len(dotations),
        "lignes_par_plan": dict(sorted(par_plan.items())),
        "simulations_detectees": len(dotations_simulees),
    }

    rapport["mouvements"] = {
        "cessions": len(tables.get("27_cessions.csv", [])),
        "historiques": len(tables.get("28_historiques.csv", [])),
        "virements_poste": len(tables.get("29_virements_poste.csv", [])),
        "documents_attaches": len(tables.get("20_documents.csv", [])),
        "numeros_serie": len(tables.get("21_numeros_serie.csv", [])),
        "ventilations_analytiques": len(tables.get("23_ventilations_analytiques.csv", [])),
    }

    comptes = set()
    for ligne in actifs:
        for champ in ("IM_CptImmo",) + COMPTES_IMMOBILISATION:
            valeur = ligne.get(champ, "").strip()
            if valeur:
                comptes.add(valeur)
    for ligne in tables.get("13_familles.csv", []):
        for champ in COMPTES_FAMILLE:
            valeur = ligne.get(champ, "").strip()
            if valeur:
                comptes.add(valeur)
    rapport["comptes_sources"] = sorted(comptes)
    ventilations_analytiques = (
        tables.get("15_familles_analytique.csv", [])
        + tables.get("23_ventilations_analytiques.csv", [])
    )
    rapport["sections_analytiques_sources"] = sorted(
        _valeurs(ventilations_analytiques, "CA_Num")
    )
    rapport["sections_analytiques_par_plan"] = [
        {"N_Analytique": plan, "CA_Num": code}
        for plan, code in sorted({
            (
                ligne.get("N_Analytique", "").strip(),
                ligne.get("CA_Num", "").strip(),
            )
            for ligne in ventilations_analytiques
            if ligne.get("N_Analytique", "").strip() and ligne.get("CA_Num", "").strip()
        })
    ]

    repartition_origine = _repartir_valeur_origine(actifs, familles_par_code)
    total_origine = repartition_origine["total"]
    rapport["valeur_origine_par_compte_immo"] = repartition_origine["par_compte"]
    rapport["valeur_origine_par_compte_famille_a_confirmer"] = repartition_origine["par_compte_famille_a_confirmer"]
    rapport["valeur_origine_par_famille"] = repartition_origine["par_famille"]
    rapport["resolution_comptes_immo"] = repartition_origine["resolutions"]
    rapport["immobilisations_sans_compte_immo"] = repartition_origine["sans_compte"]
    for index, message in repartition_origine["erreurs"]:
        erreurs.append(f"18_immobilisations.csv ligne {index} : {message}.")
    if repartition_origine["sans_compte"]:
        resolutions = repartition_origine["resolutions"]
        avec_defaut = resolutions["compte_individuel_absent_avec_defaut_famille"]
        sans_defaut = resolutions["compte_individuel_absent_sans_defaut_famille"]
        erreurs.append(
            f"18_immobilisations.csv : {repartition_origine['sans_compte']} fiche(s) sans IM_CptImmo ; "
            f"{avec_defaut} compte(s) FA_AEImmo de famille proposé(s) à confirmer manuellement, "
            f"{sans_defaut} sans compte de famille. Aucune affectation automatique."
        )
    total_dotations = Decimal("0")
    for index, ligne in enumerate(dotations, start=2):
        try:
            total_dotations += _decimaliser(ligne.get("DO_Dotation", ""))
        except ValueError as exc:
            erreurs.append(f"26_dotations.csv ligne {index} : {exc}.")
    rapport["totaux_source_fcfa"] = {
        "valeur_origine_brute": str(total_origine),
        "dotations_tous_plans_brutes_non_comparables": str(total_dotations),
    }

    rapport["controle_source_ok"] = not erreurs
    rapport["statut"] = "SOURCE_CONTROLEE_RECONCILIATION_REQUISE" if not erreurs else "SOURCE_A_CORRIGER"
    rapport["import_erp_autorise"] = False
    return rapport

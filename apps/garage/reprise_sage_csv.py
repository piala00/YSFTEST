"""Audit en lecture seule des exports CSV Sage 100 Immobilisations (.IMO).

Ce module ne dépend pas de Django et ne touche à aucune base. Il vérifie les
fichiers issus de export_sage100_immobilisations_lecture_seule.sql avant toute
étude de correspondance ou reprise dans l'ERP.
"""
from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter, defaultdict
from datetime import datetime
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
    ) + COMPTES_IMMOBILISATION + ("IM_CumulMajCptaEco", "IM_CumulMajCptaDerog"),
    "20_documents.csv": ("IM_Code", "ME_Fichier"),
    "21_numeros_serie.csv": ("IM_Code", "IM_NoSerie"),
    "22_plans_amortissement.csv": ("IM_Code", "IA_TypeAmo", "IA_Annee", "IA_Taux"),
    "23_ventilations_analytiques.csv": (
        "IM_Code", "IL_indice", "N_Analytique", "CA_Num", "IL_TRepart", "IL_VRepart",
    ),
    "26_dotations.csv": (
        "IM_Code", "DO_TypeAmo", "DO_DebutExo", "DO_FinExo", "DO_Etat", "DO_EtatOrig",
        "DO_MajCpta", "DO_ValDeb", "DO_Dotation", "CE_No", "DO_DateDeb", "DO_DateFin",
    ),
    "27_cessions.csv": (
        "IM_Code", "CE_Date", "CE_Quantite", "CE_No", "CE_NatCess", "CE_ValCess",
        "CE_Vnc", "CE_AmoEco", "CE_ValueCT", "CE_ValueLT", "CE_TVA",
        "CE_TVAReversee", "CE_Regime", "CE_Reprise", "CE_Cloture", "CE_MajCpta",
    ),
    "28_historiques.csv": (
        "IM_Code", "IH_Date", "IH_DateDeb", "IH_No", "IH_Type", "IH_ValPrec", "IH_ValNouv",
        "IH_VNC01", "IH_VNC02", "IH_ImmoAnc", "IH_AmoAnc", "IH_MajCpta", "IH_IFRS",
    ),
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
        empreinte.update(b"\0")
        chemin = racine / nom
        if not chemin.is_file():
            empreinte.update(b"<ABSENT>")
        else:
            with chemin.open("rb") as flux:
                for bloc in iter(lambda: flux.read(1024 * 1024), b""):
                    empreinte.update(bloc)
        empreinte.update(b"\0")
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


def _repartir_amortissements_cumules(lignes: list[dict[str, str]]) -> dict:
    """Ventile les cumuls comptabilisés par compte d'amortissement Sage.

    IM_CumulMajCptaEco est rattaché à IM_Compte01 (amortissement économique)
    et IM_CumulMajCptaDerog à IM_Compte03 (amortissement dérogatoire).
    Les montants restent séparés par nature, même si les deux rubriques
    utilisent le même compte général.
    """
    definitions = (
        ("ECONOMIQUE", "IM_Compte01", "IM_CumulMajCptaEco"),
        ("DEROGATOIRE", "IM_Compte03", "IM_CumulMajCptaDerog"),
    )
    groupes = {}
    erreurs = []
    sans_compte = []

    for numero, ligne in enumerate(lignes, start=2):
        immobilisation = (ligne.get("IM_Code") or "").strip()
        for nature, champ_compte, champ_montant in definitions:
            try:
                montant = _decimaliser(ligne.get(champ_montant, ""))
            except ValueError as exc:
                erreurs.append((numero, f"{champ_montant} : {exc}"))
                continue
            if montant < 0:
                erreurs.append((numero, f"{champ_montant} négatif ({montant})"))
                continue
            if montant == 0:
                continue

            compte = (ligne.get(champ_compte) or "").strip()
            if not compte:
                sans_compte.append({
                    "ligne": numero,
                    "immobilisation": immobilisation,
                    "nature": nature,
                    "champ_compte": champ_compte,
                    "cumul_fcfa": str(montant),
                })
                erreurs.append((
                    numero,
                    f"{champ_montant} non nul sans {champ_compte}; aucun compte d'amortissement ne peut être rapproché",
                ))
                continue
            if not compte.startswith("28"):
                erreurs.append((
                    numero,
                    f"{champ_compte} doit désigner un compte de classe 28 pour {nature} ({compte})",
                ))

            groupe = groupes.setdefault(compte, {
                "_immobilisations": set(),
                "cumul": Decimal("0"),
                "par_nature": {},
            })
            groupe["_immobilisations"].add(immobilisation or f"LIGNE-{numero}")
            groupe["cumul"] += montant
            detail = groupe["par_nature"].setdefault(nature, {
                "_immobilisations": set(),
                "cumul": Decimal("0"),
            })
            detail["_immobilisations"].add(immobilisation or f"LIGNE-{numero}")
            detail["cumul"] += montant

    par_compte = {}
    for compte, groupe in sorted(groupes.items()):
        par_nature = {
            nature: {
                "immobilisations": len(detail["_immobilisations"]),
                "cumul_comptabilise_fcfa": str(detail["cumul"]),
            }
            for nature, detail in sorted(groupe["par_nature"].items())
        }
        par_compte[compte] = {
            "immobilisations": len(groupe["_immobilisations"]),
            "cumul_comptabilise_fcfa": str(groupe["cumul"]),
            "par_nature": par_nature,
        }

    return {
        "par_compte": par_compte,
        "sans_compte": len(sans_compte),
        "exemples_sans_compte": sans_compte[:25],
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



PLANS_AMORTISSEMENT_SAGE = {
    0: "ECONOMIQUE",
    1: "FISCAL",
    2: "NATIF",
    3: "IFRS_ECONOMIQUE",
    4: "IFRS_NATIF",
}
ETATS_DOTATION_SAGE = {
    1: "REVISION_PLAN",
    2: "CESSION",
    3: "REBUT",
    4: "MANUEL",
    5: "ANTERIEUR",
    6: "CALCULE",
    7: "CLOTURE",
    8: "CUMUL",
    9: "INVENTAIRE",
    10: "REPRISE_DEROGATOIRE",
    11: "REEVALUATION",
    20: "SIMULATION",
}
TYPES_HISTORIQUE_SAGE = {
    0: "TOUS",
    1: "REPRISE_AMORTISSEMENTS_DEROGATOIRES",
    2: "FRACTIONNEMENT",
    3: "REVISION_PLAN",
    4: "VIREMENT_POSTE",
    5: "INVENTAIRE",
    6: "REEVALUATION",
    7: "LIMITATION_AMORTISSEMENTS_DEROGATOIRES",
    8: "FUSION",
}


def _entier_sage(valeur, libelle, erreurs, ligne, valeurs_autorisees=None, obligatoire=True):
    texte = str(valeur or "").strip()
    if not texte:
        if obligatoire:
            erreurs.append(f"{libelle} ligne {ligne} : valeur obligatoire absente.")
        return None
    try:
        nombre = Decimal(texte)
        if not nombre.is_finite() or nombre != nombre.to_integral_value():
            raise ValueError
        entier = int(nombre)
    except (InvalidOperation, ValueError):
        erreurs.append(f"{libelle} ligne {ligne} : entier invalide ({texte!r}).")
        return None
    if valeurs_autorisees is not None and entier not in valeurs_autorisees:
        domaine = ", ".join(str(v) for v in sorted(valeurs_autorisees))
        erreurs.append(f"{libelle} ligne {ligne} : valeur {entier} hors domaine ({domaine}).")
        return None
    return entier


def _date_sage(valeur, libelle, erreurs, ligne, obligatoire=False):
    texte = str(valeur or "").strip()
    if not texte:
        if obligatoire:
            erreurs.append(f"{libelle} ligne {ligne} : date obligatoire absente.")
        return None
    for format_date in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(texte[:10], format_date).date()
        except ValueError:
            continue
    erreurs.append(f"{libelle} ligne {ligne} : date invalide ({texte!r}).")
    return None


def _decimal_sage_ligne(ligne, champ, fichier, numero, erreurs):
    try:
        return _decimaliser(ligne.get(champ, ""))
    except ValueError as exc:
        erreurs.append(f"{fichier} ligne {numero} : {champ} : {exc}.")
        return None


def _analyser_dotations(tables, erreurs):
    nom = "26_dotations.csv"
    lignes = tables.get(nom, [])
    groupes = {}
    synthese = {}
    lignes_par_plan = Counter()
    comptabilisation = Counter()
    total_non_comparable = Decimal("0")
    simulations = 0
    references_cession = []
    plans_valides = set(PLANS_AMORTISSEMENT_SAGE)

    for numero, ligne in enumerate(lignes, start=2):
        immobilisation = (ligne.get("IM_Code") or "").strip()
        plan = _entier_sage(ligne.get("DO_TypeAmo"), "DO_TypeAmo", erreurs, numero, plans_valides)
        etat = _entier_sage(
            ligne.get("DO_Etat"), "DO_Etat", erreurs, numero,
            set(ETATS_DOTATION_SAGE),
        )
        etat_orig = _entier_sage(
            ligne.get("DO_EtatOrig"), "DO_EtatOrig", erreurs, numero,
            set(ETATS_DOTATION_SAGE), obligatoire=False,
        )
        maj_cpta = _entier_sage(
            ligne.get("DO_MajCpta"), "DO_MajCpta", erreurs, numero, {0, 1},
        )
        debut = _date_sage(ligne.get("DO_DebutExo"), "DO_DebutExo", erreurs, numero, obligatoire=True)
        fin = _date_sage(ligne.get("DO_FinExo"), "DO_FinExo", erreurs, numero, obligatoire=True)
        date_debut = _date_sage(ligne.get("DO_DateDeb"), "DO_DateDeb", erreurs, numero)
        date_fin = _date_sage(ligne.get("DO_DateFin"), "DO_DateFin", erreurs, numero)
        valeur_debut = _decimal_sage_ligne(ligne, "DO_ValDeb", nom, numero, erreurs)
        dotation = _decimal_sage_ligne(ligne, "DO_Dotation", nom, numero, erreurs)
        cession_no = _entier_sage(
            ligne.get("CE_No"), "CE_No (cession rattachée)", erreurs, numero, obligatoire=False,
        )
        if immobilisation and cession_no not in (None, 0):
            references_cession.append({
                "immobilisation": immobilisation,
                "numero_cession": cession_no,
                "ligne_csv": numero,
            })

        if debut and fin and fin < debut:
            erreurs.append(f"{nom} ligne {numero} : DO_FinExo précède DO_DebutExo.")
        if date_debut and date_fin and date_fin < date_debut:
            erreurs.append(f"{nom} ligne {numero} : DO_DateFin précède DO_DateDeb.")
        if etat == 20 or etat_orig == 20:
            simulations += 1
        if plan is not None:
            lignes_par_plan[str(plan)] += 1
        if maj_cpta is not None:
            comptabilisation[maj_cpta] += 1
        if dotation is not None:
            total_non_comparable += dotation

        if (
            not immobilisation or plan is None or etat is None or maj_cpta is None
            or debut is None or fin is None or valeur_debut is None or dotation is None
            or (ligne.get("CE_No", "").strip() and cession_no is None)
        ):
            continue

        # Sage 100 V12.10 : l'index IDO_PLAN distingue aussi DO_DateDeb et
        # DO_DateFin. Les omettre fusionnerait des périodes distinctes.
        cle = (
            immobilisation, plan, debut.isoformat(), fin.isoformat(),
            date_debut.isoformat() if date_debut else None,
            date_fin.isoformat() if date_fin else None,
            etat, etat_orig, maj_cpta, cession_no,
        )
        groupe = groupes.setdefault(cle, {
            "immobilisation": immobilisation,
            "plan": plan,
            "libelle_plan": PLANS_AMORTISSEMENT_SAGE[plan],
            "date_debut_exercice": debut.isoformat(),
            "date_fin_exercice": fin.isoformat(),
            "date_debut_dotation": date_debut.isoformat() if date_debut else None,
            "date_fin_dotation": date_fin.isoformat() if date_fin else None,
            "numero_cession": cession_no,
            "etat": etat,
            "libelle_etat": ETATS_DOTATION_SAGE[etat],
            "etat_orig": etat_orig,
            "libelle_etat_orig": ETATS_DOTATION_SAGE.get(etat_orig) if etat_orig is not None else None,
            "mise_en_comptabilite": bool(maj_cpta),
            "nombre_lignes": 0,
            "dotation": Decimal("0"),
            "valeurs_debut": set(),
            "cessions": set(),
        })
        groupe["nombre_lignes"] += 1
        groupe["dotation"] += dotation
        groupe["valeurs_debut"].add(str(valeur_debut))
        if cession_no not in (None, 0):
            groupe["cessions"].add(cession_no)

        cle_synthese = (plan, etat, etat_orig, maj_cpta)
        resume = synthese.setdefault(cle_synthese, {
            "plan": plan,
            "libelle_plan": PLANS_AMORTISSEMENT_SAGE[plan],
            "etat": etat,
            "libelle_etat": ETATS_DOTATION_SAGE[etat],
            "etat_orig": etat_orig,
            "libelle_etat_orig": ETATS_DOTATION_SAGE.get(etat_orig) if etat_orig is not None else None,
            "mise_en_comptabilite": bool(maj_cpta),
            "nombre_lignes": 0,
            "dotation": Decimal("0"),
        })
        resume["nombre_lignes"] += 1
        resume["dotation"] += dotation

    par_bien_plan = []
    for groupe in groupes.values():
        par_bien_plan.append({
            **{k: v for k, v in groupe.items() if k not in {"dotation", "valeurs_debut", "cessions"}},
            "dotation_fcfa": str(groupe["dotation"]),
            "valeurs_debut_exercice_fcfa": sorted(groupe["valeurs_debut"], key=Decimal),
            "numeros_cessions_rattachees": sorted(groupe["cessions"]),
        })
    par_bien_plan.sort(key=lambda g: (
        g["immobilisation"], g["plan"], g["date_debut_exercice"], g["date_fin_exercice"],
        g["date_debut_dotation"] or "", g["date_fin_dotation"] or "",
        g["etat"], g["etat_orig"] if g["etat_orig"] is not None else -1,
        int(g["mise_en_comptabilite"]),
        g["numero_cession"] if g["numero_cession"] is not None else -1,
    ))

    synthese_lignes = []
    for resume in synthese.values():
        synthese_lignes.append({
            **{k: v for k, v in resume.items() if k != "dotation"},
            "dotation_fcfa": str(resume["dotation"]),
        })
    synthese_lignes.sort(key=lambda g: (
        g["plan"], g["etat"], g["etat_orig"] if g["etat_orig"] is not None else -1,
        int(g["mise_en_comptabilite"]),
    ))

    if simulations:
        erreurs.append(f"{nom} : {simulations} dotation(s) simulée(s) (état 20) ; export à refaire.")

    return {
        "lignes": len(lignes),
        "lignes_par_plan": dict(sorted(lignes_par_plan.items())),
        "simulations_detectees": simulations,
        "lignes_maj_cpta_oui": comptabilisation[1],
        "lignes_maj_cpta_non": comptabilisation[0],
        "par_bien_plan_exercice_et_etat": par_bien_plan,
        "synthese_par_plan_et_etat": synthese_lignes,
        "_references_cession": references_cession,
        "montant_total_tous_plans_non_comparable": str(total_non_comparable),
        "interpretation": (
            "Les lignes restent séparées par immobilisation, plan, exercice, état et état de comptabilisation. "
            "Ne pas additionner les états ou les plans entre eux pour produire un cumul comptable."
        ),
    }


def _analyser_historiques(tables, erreurs):
    nom = "28_historiques.csv"
    lignes = tables.get(nom, [])
    groupes = {}
    for numero, ligne in enumerate(lignes, start=2):
        immobilisation = (ligne.get("IM_Code") or "").strip()
        date_traitement = _date_sage(ligne.get("IH_Date"), "IH_Date", erreurs, numero, obligatoire=True)
        date_debut = _date_sage(ligne.get("IH_DateDeb"), "IH_DateDeb", erreurs, numero)
        numero_historique = _entier_sage(ligne.get("IH_No"), "IH_No", erreurs, numero)
        type_historique = _entier_sage(
            ligne.get("IH_Type"), "IH_Type", erreurs, numero, set(TYPES_HISTORIQUE_SAGE),
        )
        ifrs = _entier_sage(ligne.get("IH_IFRS"), "IH_IFRS", erreurs, numero, {0, 1})
        maj_cpta = _entier_sage(ligne.get("IH_MajCpta"), "IH_MajCpta", erreurs, numero, {0, 1})
        valeurs = {}
        for champ in ("IH_ValPrec", "IH_ValNouv", "IH_VNC01", "IH_VNC02"):
            valeurs[champ] = _decimal_sage_ligne(ligne, champ, nom, numero, erreurs)
        if (
            not immobilisation or date_traitement is None or numero_historique is None
            or type_historique is None or ifrs is None or maj_cpta is None
            or any(valeur is None for valeur in valeurs.values())
        ):
            continue

        cle = (immobilisation, type_historique, ifrs)
        groupe = groupes.setdefault(cle, {
            "immobilisation": immobilisation,
            "type": type_historique,
            "libelle_type": TYPES_HISTORIQUE_SAGE[type_historique],
            "norme": "IFRS" if ifrs else "NATIONALE",
            "nombre_evenements": 0,
            "nombre_comptabilises": 0,
            "nombre_non_comptabilises": 0,
            "_dernier_ordre": None,
            "dernier_evenement": None,
        })
        groupe["nombre_evenements"] += 1
        groupe["nombre_comptabilises"] += int(maj_cpta == 1)
        groupe["nombre_non_comptabilises"] += int(maj_cpta == 0)
        ordre = (date_debut or date_traitement, numero_historique)
        if groupe["_dernier_ordre"] is None or ordre > groupe["_dernier_ordre"]:
            groupe["_dernier_ordre"] = ordre
            groupe["dernier_evenement"] = {
                "numero": numero_historique,
                "date_traitement": date_traitement.isoformat(),
                "date_debut": date_debut.isoformat() if date_debut else None,
                "valeur_precedente_fcfa": str(valeurs["IH_ValPrec"]),
                "valeur_nouvelle_fcfa": str(valeurs["IH_ValNouv"]),
                "vnc_economique_fcfa": str(valeurs["IH_VNC01"]),
                "vnc_fiscale_fcfa": str(valeurs["IH_VNC02"]),
                "compte_immobilisation_ancien": (ligne.get("IH_ImmoAnc") or "").strip(),
                "compte_amortissement_ancien": (ligne.get("IH_AmoAnc") or "").strip(),
                "mise_en_comptabilite": bool(maj_cpta),
            }

    resultat = []
    for groupe in groupes.values():
        groupe.pop("_dernier_ordre", None)
        resultat.append(groupe)
    resultat.sort(key=lambda g: (g["immobilisation"], g["type"], g["norme"]))
    return {"lignes": len(lignes), "par_bien_type_et_norme": resultat}


def _analyser_cessions(tables, erreurs):
    """Préserve les valeurs de cession sans inventer de lien avec le grand livre.

    CE_No est le compteur de F_CESSION, pas EC_No. CE_MajCpta indique un
    état de mise à jour comptable, mais ne fournit pas l'identifiant d'une
    écriture. Les totaux restent donc une synthèse historique .IMO.
    """
    nom = "27_cessions.csv"
    lignes = tables.get(nom, [])
    groupes = {}
    numeros_vus = {}
    champs_montants = (
        ("montant_cession_fcfa", "CE_ValCess"),
        ("vnc_fcfa", "CE_Vnc"),
        ("amortissements_economiques_fcfa", "CE_AmoEco"),
        ("amortissements_residuels_fcfa", "CE_AmoResidu"),
        ("amortissements_economiques_ifrs_fcfa", "CE_AmoEcolFRS"),
        ("plus_value_court_terme_fcfa", "CE_ValueCT"),
        ("plus_value_long_terme_fcfa", "CE_ValueLT"),
        ("tva_fcfa", "CE_TVA"),
        ("tva_reversee_fcfa", "CE_TVAReversee"),
    )
    agregats_etat = {
        True: {"nombre": 0, **{sortie: Decimal("0") for sortie, _ in champs_montants}},
        False: {"nombre": 0, **{sortie: Decimal("0") for sortie, _ in champs_montants}},
    }
    agregats_nature = {}

    for numero, ligne in enumerate(lignes, start=2):
        immobilisation = (ligne.get("IM_Code") or "").strip()
        numero_cession = _entier_sage(ligne.get("CE_No"), "CE_No", erreurs, numero)
        if numero_cession is not None:
            if numero_cession in numeros_vus:
                erreurs.append(
                    f"{nom} ligne {numero} : CE_No dupliqué {numero_cession} "
                    f"(déjà utilisé par {numeros_vus[numero_cession]})."
                )
            else:
                numeros_vus[numero_cession] = immobilisation
        date_cession = _date_sage(ligne.get("CE_Date"), "CE_Date", erreurs, numero, obligatoire=True)
        quantite = _decimal_sage_ligne(ligne, "CE_Quantite", nom, numero, erreurs)
        regle_tva_brute = str(ligne.get("CE_Regle") or "").strip()
        regle_tva = _entier_sage(
            regle_tva_brute, "CE_Regle", erreurs, numero, {0, 1}, obligatoire=False
        )
        taux_tva = _decimal_sage_ligne(ligne, "CE_Taux", nom, numero, erreurs)
        commentaire = str(ligne.get("CE_Commentaire") or "").strip()
        nature_brute = str(ligne.get("CE_NatCess") or "").strip()
        nature = _entier_sage(
            nature_brute, "CE_NatCess", erreurs, numero, set(range(10)), obligatoire=False
        )
        cloture = _entier_sage(ligne.get("CE_Cloture"), "CE_Cloture", erreurs, numero, {0, 1})
        maj_cpta = _entier_sage(ligne.get("CE_MajCpta"), "CE_MajCpta", erreurs, numero, {0, 1})
        regime_brut = str(ligne.get("CE_Regime") or "").strip()
        regime = _entier_sage(
            regime_brut, "CE_Regime", erreurs, numero, {0, 1}, obligatoire=False
        )
        reprise_brute = str(ligne.get("CE_Reprise") or "").strip()
        reprise = _entier_sage(
            reprise_brute, "CE_Reprise", erreurs, numero, {0, 1}, obligatoire=False
        )
        montants = {
            sortie: _decimal_sage_ligne(ligne, champ, nom, numero, erreurs)
            for sortie, champ in champs_montants
        }
        if (
            not immobilisation or numero_cession is None or date_cession is None or quantite is None
            or cloture is None or maj_cpta is None
            or (regle_tva_brute and regle_tva is None)
            or taux_tva is None
            or (nature_brute and nature is None)
            or (regime_brut and regime is None)
            or (reprise_brute and reprise is None)
            or any(valeur is None for valeur in montants.values())
        ):
            continue

        groupe = groupes.setdefault(immobilisation, {
            "immobilisation": immobilisation,
            "nombre_cessions": 0,
            "nombre_comptabilisees": 0,
            "nombre_non_comptabilisees": 0,
            "nombre_cloturees": 0,
            "quantite_cedee": Decimal("0"),
            "evenements": [],
        })
        groupe["nombre_cessions"] += 1
        groupe["nombre_comptabilisees"] += int(maj_cpta == 1)
        groupe["nombre_non_comptabilisees"] += int(maj_cpta == 0)
        groupe["nombre_cloturees"] += int(cloture == 1)
        groupe["quantite_cedee"] += quantite
        groupe["evenements"].append({
            "numero": numero_cession,
            "date": date_cession.isoformat(),
            "quantite_cedee": str(quantite),
            "nature_cession_code": nature,
            "regle_tva_code": regle_tva,
            "taux_tva": str(taux_tva),
            "commentaire": commentaire,
            **{sortie: str(valeur) for sortie, valeur in montants.items()},
            "regime_plus_values": bool(regime) if regime is not None else None,
            "reprise_amortissement_exceptionnel": bool(reprise) if reprise is not None else None,
            "cloturee": bool(cloture),
            "mise_en_comptabilite": bool(maj_cpta),
        })

        etat = agregats_etat[bool(maj_cpta)]
        etat["nombre"] += 1
        for sortie, valeur in montants.items():
            etat[sortie] += valeur

        cle_nature = str(nature) if nature is not None else "NON_RENSEIGNEE"
        nature_stats = agregats_nature.setdefault(
            cle_nature,
            {
                "nombre": 0,
                **{sortie: Decimal("0") for sortie, _ in champs_montants},
            },
        )
        nature_stats["nombre"] += 1
        for sortie, valeur in montants.items():
            nature_stats[sortie] += valeur

    resultat = sorted(groupes.values(), key=lambda g: g["immobilisation"])
    for groupe in resultat:
        groupe["quantite_cedee"] = str(groupe["quantite_cedee"])
        groupe["evenements"].sort(key=lambda e: (e["date"], e["numero"]))

    def serialiser_montants(stats):
        return {
            "nombre": stats["nombre"],
            **{
                cle: str(valeur)
                for cle, valeur in stats.items()
                if cle != "nombre"
            },
        }

    par_nature = []
    for code, stats in sorted(
        agregats_nature.items(),
        key=lambda item: (item[0] == "NON_RENSEIGNEE", int(item[0]) if item[0] != "NON_RENSEIGNEE" else 99),
    ):
        par_nature.append({
            "nature_cession_code": int(code) if code != "NON_RENSEIGNEE" else None,
            **serialiser_montants(stats),
        })

    return {
        "lignes": len(lignes),
        "par_bien": resultat,
        "synthese": {
            "nombre": sum(stats["nombre"] for stats in agregats_etat.values()),
            "non_comparable_au_solde_gl": True,
            "quantite_cedee_non_totalisee": True,
            "motif_quantite_non_totalisee": (
                "Le champ CE_Quantite ne fournit pas d’unité commune entre immobilisations ; "
                "consulter les quantités par bien et par événement."
            ),
            "par_mise_en_comptabilite": [
                {"mise_en_comptabilite": True, **serialiser_montants(agregats_etat[True])},
                {"mise_en_comptabilite": False, **serialiser_montants(agregats_etat[False])},
            ],
            "par_nature": par_nature,
        },
    }

def _analyser_virements_poste(tables, erreurs):
    nom = "29_virements_poste.csv"
    lignes = tables.get(nom, [])
    groupes = {}
    for numero, ligne in enumerate(lignes, start=2):
        immobilisation = (ligne.get("IM_Code") or "").strip()
        date_virement = _date_sage(ligne.get("VP_Date"), "VP_Date", erreurs, numero, obligatoire=True)
        if not immobilisation or date_virement is None:
            continue
        groupe = groupes.setdefault(immobilisation, {
            "immobilisation": immobilisation,
            "nombre_virements": 0,
            "evenements": [],
        })
        groupe["nombre_virements"] += 1
        groupe["evenements"].append({
            "date": date_virement.isoformat(),
            "compte_immobilisation_ancien": (ligne.get("VP_ImmoAnc") or "").strip(),
            "compte_immobilisation_nouveau": (ligne.get("VP_ImmoNouv") or "").strip(),
            "compte_amortissement_ancien": (ligne.get("VP_AmoAnc") or "").strip(),
            "compte_amortissement_nouveau": (ligne.get("VP_AmoNouv") or "").strip(),
        })
    resultat = sorted(groupes.values(), key=lambda g: g["immobilisation"])
    for groupe in resultat:
        groupe["evenements"].sort(key=lambda e: e["date"])
    return {"lignes": len(lignes), "par_bien": resultat}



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
        "Les cumuls IM_CumulMajCptaEco et IM_CumulMajCptaDerog sont rapprochés séparément via IM_Compte01 et IM_Compte03 ; les écarts restent indicatifs.",
        "IM_CptImmo est le compte porté par la fiche immobilisation ; FA_AEImmo est le compte par défaut de la famille, modifiable au niveau du bien. Si IM_CptImmo est vide, FA_AEImmo est présenté comme candidat à confirmer, jamais affecté automatiquement.",
        "Le solde des comptes 2/28 doit être contrôlé séparément avec le grand livre .MAE.",
        "Les dotations sont ventilées par bien, plan, exercice, état et drapeau DO_MajCpta ; les états et plans ne doivent pas être additionnés entre eux.",
        "DO_MajCpta indique l'état de mise en comptabilité mais ne fournit pas une clé EC_No ; CE_No est un numéro de cession, pas un identifiant d'écriture comptable.",
        "Les montants et natures de cession .IMO sont synthétisés par statut de mise en comptabilité ; CE_No n'étant pas EC_No, aucune égalité automatique avec le grand livre n'est conclue.",
        "SYSCOHADA distingue les cessions non courantes (81/82) des cessions courantes (654/754, notamment chez les transporteurs) ; le pré-contrôle ne choisit aucun compte de cession.",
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
        "dotations": {
            "lignes": 0, "lignes_par_plan": {}, "simulations_detectees": 0,
            "lignes_maj_cpta_oui": 0, "lignes_maj_cpta_non": 0,
            "par_bien_plan_exercice_et_etat": [], "synthese_par_plan_et_etat": [],
            "montant_total_tous_plans_non_comparable": "0",
        },
        "historiques": {"lignes": 0, "par_bien_type_et_norme": []},
        "cessions": {
            "lignes": 0,
            "par_bien": [],
            "synthese": {
                "nombre": 0,
                "non_comparable_au_solde_gl": True,
                "quantite_cedee_non_totalisee": True,
                "motif_quantite_non_totalisee": (
                    "Le champ CE_Quantite ne fournit pas d’unité commune entre immobilisations ; "
                    "consulter les quantités par bien et par événement."
                ),
                "par_mise_en_comptabilite": [],
                "par_nature": [],
            },
        },
        "virements_poste": {"lignes": 0, "par_bien": []},
        "mouvements": {"cessions": 0, "historiques": 0, "virements_poste": 0},
        "relations_orphelines": {},
        "comptes_sources": [],
        "sections_analytiques_sources": [],
        "sections_analytiques_par_plan": [],
        "valeur_origine_par_compte_immo": {},
        "valeur_origine_par_compte_famille_a_confirmer": {},
        "valeur_origine_par_famille": {},
        "amortissements_cumules_par_compte": {},
        "amortissements_cumules_sans_compte": [],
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

    rapport["cessions"] = _analyser_cessions(tables, erreurs)
    dotations = _analyser_dotations(tables, erreurs)
    cessions_par_numero = {
        evenement["numero"]: bien["immobilisation"]
        for bien in rapport["cessions"]["par_bien"]
        for evenement in bien["evenements"]
    }
    for reference in dotations.pop("_references_cession"):
        numero_cession = reference["numero_cession"]
        immobilisation_cession = cessions_par_numero.get(numero_cession)
        if immobilisation_cession is None:
            erreurs.append(
                f"26_dotations.csv ligne {reference['ligne_csv']} : "
                f"CE_No {numero_cession} ne référence aucune cession exportée."
            )
        elif immobilisation_cession != reference["immobilisation"]:
            erreurs.append(
                f"26_dotations.csv ligne {reference['ligne_csv']} : "
                f"CE_No {numero_cession} appartient à {immobilisation_cession}, "
                f"pas à {reference['immobilisation']}."
            )
    rapport["dotations"] = dotations
    rapport["historiques"] = _analyser_historiques(tables, erreurs)
    rapport["virements_poste"] = _analyser_virements_poste(tables, erreurs)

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
    amortissements = _repartir_amortissements_cumules(actifs)
    rapport["amortissements_cumules_par_compte"] = amortissements["par_compte"]
    rapport["amortissements_cumules_sans_compte"] = amortissements["exemples_sans_compte"]
    for index, message in amortissements["erreurs"]:
        erreurs.append(f"18_immobilisations.csv ligne {index} : {message}.")

    rapport["totaux_source_fcfa"] = {
        "valeur_origine_brute": str(total_origine),
        "dotations_tous_plans_brutes_non_comparables": rapport["dotations"]["montant_total_tous_plans_non_comparable"],
    }

    rapport["controle_source_ok"] = not erreurs
    rapport["statut"] = "SOURCE_CONTROLEE_RECONCILIATION_REQUISE" if not erreurs else "SOURCE_A_CORRIGER"
    rapport["import_erp_autorise"] = False
    return rapport

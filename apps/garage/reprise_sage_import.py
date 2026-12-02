"""Import transactionnel des fiches d'immobilisations Sage 100.

Le périmètre est volontairement distinct de la reprise comptable : les fiches,
leurs liens et leur instantané source sont importés, mais aucune écriture ni
dotation historique n'est créée ici. Les plans et mouvements non représentables
sont conservés dans l'instantané pour une phase de rapprochement ultérieure.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.comptabilite.models import Compte
from apps.transport.models import Vehicule

from .models_magasin import Immobilisation
from .models_reprise_sage import RepriseSageImmobilisation
from .reprise_sage_csv import (
    ErreurExportCSV,
    FICHIERS_REQUIS,
    _decimaliser,
    _lire_csv,
    auditer_dossier,
    empreinte_export_csv,
)
from .reprise_sage_mapping import auditer_mapping_comptes
from .reprise_sage_mae import FICHIERS_MAE_REQUIS


CHAMPS_IMPORT = {
    "18_immobilisations.csv": (
        "IM_Code", "IM_Intitule", "FA_CodeFamille", "LI_No", "IM_ValAcq",
        "IM_DateAcq", "IM_DateServ", "IM_CptImmo", "IM_TypeImmo",
        "IM_Immatriculation", "IM_Residuel", "IM_Residu", "IM_ModeAmort01",
        "IM_Depart01", "IM_Prorata01", "IM_NbAnnee01", "IM_NbMois01",
        "IM_BaseAmort01", "IM_Compte01", "IM_Compte02", "IM_CodeRattache",
    ),
    "13_familles.csv": ("FA_CodeFamille", "FA_AEImmo", "FA_Compte01", "FA_Compte02"),
    "16_lieux.csv": ("LI_No", "LI_Intitule", "LI_Ville"),
    "21_numeros_serie.csv": ("IM_Code", "IM_NoSerie"),
    "22_plans_amortissement.csv": ("IM_Code", "IA_TypeAmo", "IA_Annee", "IA_Taux"),
}


def _normaliser_code(valeur):
    return str(valeur or "").strip()


def _code_plan(valeur):
    code = _normaliser_code(valeur).upper()
    return code[:-2] if code.endswith(".0") else code


def _entier(valeur, libelle, obligatoire=False, defaut=0):
    texte = _normaliser_code(valeur).replace(",", ".")
    if not texte:
        if obligatoire:
            raise ValidationError(f"{libelle} est obligatoire.")
        return defaut
    try:
        nombre = Decimal(texte)
    except InvalidOperation as exc:
        raise ValidationError(f"{libelle} n'est pas un entier valide : {texte!r}.") from exc
    if not nombre.is_finite() or nombre != nombre.to_integral_value():
        raise ValidationError(f"{libelle} n'est pas un entier valide : {texte!r}.")
    return int(nombre)


def _date_sage(valeur, libelle):
    texte = _normaliser_code(valeur)
    if not texte:
        raise ValidationError(f"{libelle} est obligatoire dans l'export Sage.")
    for format_date in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(texte[:10], format_date).date()
        except ValueError:
            continue
    raise ValidationError(f"{libelle} contient une date non reconnue : {texte!r}.")


def _montant_entier(valeur, libelle, obligatoire=False):
    texte = _normaliser_code(valeur)
    if not texte and not obligatoire:
        return Decimal("0")
    try:
        nombre = _decimaliser(texte)
    except ValueError as exc:
        raise ValidationError(f"{libelle} : {exc}.") from exc
    if nombre != nombre.to_integral_value():
        raise ValidationError(
            f"{libelle} contient des décimales non représentables dans le fichier des immobilisations ERP : {texte!r}."
        )
    return nombre


def _empreinte(donnees):
    contenu = json.dumps(donnees, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def _empreinte_sha256_valide(valeur):
    texte = str(valeur or "").strip().lower()
    return len(texte) == 64 and all(caractere in "0123456789abcdef" for caractere in texte)


def _empreinte_erp_champs(champs):
    donnees = {}
    for nom, valeur in champs.items():
        if nom in {"compte_immobilisation", "compte_amortissement", "compte_dotation", "journal", "vehicule", "immobilisation_principale"}:
            donnees[nom] = getattr(valeur, "pk", None)
        elif isinstance(valeur, (date, datetime)):
            donnees[nom] = valeur.isoformat()
        elif isinstance(valeur, Decimal):
            donnees[nom] = str(valeur)
        else:
            donnees[nom] = valeur
    return _empreinte(donnees)


def _empreinte_erp_fiche(fiche, inclure_rattachement=True):
    champs = {
        "designation": fiche.designation,
        "reference_serie": fiche.reference_serie,
        "emplacement": fiche.emplacement,
        "date_acquisition": fiche.date_acquisition,
        "date_mise_en_service": fiche.date_mise_en_service,
        "reprise_sage_a_rapprocher": fiche.reprise_sage_a_rapprocher,
        "valeur_origine": fiche.valeur_origine,
        "valeur_residuelle": fiche.valeur_residuelle,
        "duree_mois": fiche.duree_mois,
        "mode_amortissement": fiche.mode_amortissement,
        "compte_immobilisation": fiche.compte_immobilisation,
        "compte_amortissement": fiche.compte_amortissement,
        "compte_dotation": fiche.compte_dotation,
        "journal": fiche.journal,
        "vehicule": fiche.vehicule,
    }
    if inclure_rattachement:
        champs["immobilisation_principale"] = fiche.immobilisation_principale
    return _empreinte_erp_champs(champs)


def _lire_table(racine, nom, colonnes_requises):
    chemin = racine / nom
    if not chemin.is_file():
        raise ValidationError(f"Fichier source requis absent : {nom}.")
    try:
        entetes, lignes, _, _ = _lire_csv(chemin, "auto")
    except (OSError, ErreurExportCSV) as exc:
        raise ValidationError(f"{nom} : {exc}") from exc
    manquantes = [colonne for colonne in colonnes_requises if colonne not in entetes]
    if manquantes:
        raise ValidationError(f"{nom} : colonnes d'import absentes : {', '.join(manquantes)}.")
    return lignes


def _lignes_bien(tables, nom, code):
    return sorted(
        [ligne for ligne in tables.get(nom, []) if _normaliser_code(ligne.get("IM_Code")) == code],
        key=lambda ligne: json.dumps(ligne, ensure_ascii=False, sort_keys=True),
    )


def _resoudre_compte(code, role, contexte, correspondances, comptes, erreurs):
    code = _normaliser_code(code)
    if not code:
        erreurs.append(f"{contexte} : compte source Sage absent.")
        return None
    correspondance = correspondances.get(code)
    if not correspondance:
        erreurs.append(f"{contexte} : compte source Sage {code} sans correspondance approuvée.")
        return None
    if correspondance.get("role") != role:
        erreurs.append(
            f"{contexte} : le compte Sage {code} est validé comme {correspondance.get('role')}, "
            f"mais le rôle {role} est requis."
        )
        return None
    cible = _normaliser_code(correspondance.get("compte_erp_cible"))
    compte = comptes.get(cible)
    if compte is None or not compte.actif:
        erreurs.append(f"{contexte} : compte ERP cible absent ou inactif : {cible}.")
        return None
    return compte


def importer_immobilisations_sage(
    dossier_imo,
    rapport_imo,
    rapport_mae,
    chemin_mapping,
    source_dossier,
    appliquer=False,
):
    """Prépare ou applique l'import des fiches, avec lien source et idempotence."""
    racine = Path(dossier_imo).expanduser()
    source_dossier = _normaliser_code(source_dossier)
    erreurs = []
    avertissements = [
        "Aucune écriture comptable, dotation, cession ou solde d'ouverture n'est créé par cet import.",
        "Les plans, dotations, cessions, historiques, virements, ventilations et métadonnées de documents sont conservés dans le lien source JSON.",
        "Seuls les biens détenus (IM_TypeImmo=0) sont créés comme fiches patrimoniales ERP.",
        "Aucun plan d'amortissement n'est activé avant la reprise des soldes d'ouverture et dotations historiques ; tous les plans Sage restent distincts dans l'instantané.",
        "Une mise à jour source est refusée si les champs gérés de la fiche ERP ont été modifiés manuellement.",
    ]
    resultat = {
        "source": "Sage 100 Immobilisations (.IMO)",
        "source_dossier": source_dossier,
        "mode": "APPLICATION" if appliquer else "SIMULATION",
        "immobilisations_source": 0,
        "crees": 0,
        "mises_a_jour": 0,
        "deja_importees": 0,
        "actions": [],
        "erreurs": erreurs,
        "avertissements": avertissements,
        "source_imo_controle_ok": False,
        "source_mae_controle_ok": False,
        "empreinte_source_imo": None,
        "empreinte_source_mae": None,
        "mapping_valide": False,
        "import_fiches_erp_autorise": False,
        "import_comptable_autorise": False,
        "ecritures_comptables_creees": 0,
        "dotations_comptables_creees": 0,
        "rattachements_modifies": 0,
        "statut": "IMPORT_A_CORRIGER",
    }

    if not source_dossier or len(source_dossier) > 120:
        erreurs.append("Identifiant source-dossier obligatoire (120 caractères maximum).")
    if not isinstance(rapport_imo, dict) or not rapport_imo.get("controle_source_ok"):
        erreurs.append("Le rapport .IMO fourni doit être contrôlé sans erreur.")
    if not isinstance(rapport_mae, dict) or not rapport_mae.get("controle_source_ok"):
        erreurs.append("Le rapport .MAE fourni doit être contrôlé sans erreur.")
    if erreurs:
        return resultat

    rapport_imo_frais = auditer_dossier(racine)
    if not rapport_imo_frais.get("controle_source_ok"):
        erreurs.extend(rapport_imo_frais.get("erreurs", []))
        return resultat
    empreinte_imo = str(rapport_imo_frais.get("empreinte_export", "") or "").strip().lower()
    empreinte_imo_fournie = str(rapport_imo.get("empreinte_export", "") or "").strip().lower()
    if (
        not _empreinte_sha256_valide(empreinte_imo)
        or not _empreinte_sha256_valide(empreinte_imo_fournie)
        or empreinte_imo_fournie != empreinte_imo
        or rapport_imo.get("immobilisations") != rapport_imo_frais.get("immobilisations")
        or set(rapport_imo.get("comptes_sources", [])) != set(rapport_imo_frais.get("comptes_sources", []))
    ):
        erreurs.append(
            "Le rapport .IMO fourni ne correspond plus exactement aux CSV présents "
            "(empreinte SHA-256 différente ou absente) ; régénérez le rapport."
        )
        return resultat

    rapprochement_mae = rapport_mae.get("rapprochement_immobilisations", {})
    if not rapprochement_mae.get("effectue"):
        erreurs.append("Le rapport .MAE doit contenir le rapprochement du rapport .IMO.")
        return resultat
    empreinte_mae = str(rapport_mae.get("empreinte_export", "") or "").strip().lower()
    empreinte_imo_mae = str(rapprochement_mae.get("empreinte_imo", "") or "").strip().lower()
    if not _empreinte_sha256_valide(empreinte_mae):
        erreurs.append("Le rapport .MAE ne contient pas une empreinte SHA-256 valide ; régénérez le rapport.")
        return resultat
    if empreinte_imo_mae != empreinte_imo:
        erreurs.append(
            "Le rapport .MAE a été rapproché d'un autre export .IMO ou d'une version antérieure ; "
            "régénérez le rapprochement .MAE."
        )
        return resultat
    dossier_mae = Path(str(rapport_mae.get("dossier", "") or "")).expanduser()
    if not dossier_mae.is_dir():
        erreurs.append("Le dossier CSV .MAE du rapport est absent ou inaccessible ; réexportez et contrôlez la comptabilité Sage.")
        return resultat
    empreinte_mae_fraiche = empreinte_export_csv(dossier_mae, tuple(FICHIERS_MAE_REQUIS))
    if empreinte_mae_fraiche != empreinte_mae:
        erreurs.append(
            "Le rapport .MAE ne correspond plus exactement aux CSV présents "
            "(empreinte SHA-256 différente) ; régénérez le rapport comptable."
        )
        return resultat
    resultat["empreinte_source_imo"] = empreinte_imo
    resultat["empreinte_source_mae"] = empreinte_mae_fraiche
    sources_imo = set(rapport_imo_frais.get("comptes_sources", []))
    sources_mae = set(rapprochement_mae.get("comptes_sources", []))
    if sources_imo != sources_mae:
        erreurs.append("Le rapprochement .MAE ne correspond pas aux comptes du rapport .IMO actuel.")
        return resultat

    comptes_erp = list(Compte.objects.values("numero", "intitule", "actif"))
    rapport_mapping = auditer_mapping_comptes(rapport_mae, chemin_mapping, comptes_erp)
    resultat["source_imo_controle_ok"] = True
    resultat["source_mae_controle_ok"] = True
    resultat["mapping_valide"] = bool(rapport_mapping.get("mapping_valide"))
    if not rapport_mapping.get("mapping_valide"):
        erreurs.extend(rapport_mapping.get("erreurs", []))
        return resultat

    correspondances = {
        ligne["compte_source_sage"]: ligne
        for ligne in rapport_mapping.get("correspondances", [])
    }
    comptes = {compte.numero: compte for compte in Compte.objects.all()}
    liens_existants = {
        lien.source_code: lien
        for lien in RepriseSageImmobilisation.objects.filter(source_dossier=source_dossier).select_related(
            "immobilisation", "immobilisation__immobilisation_principale"
        )
    }

    noms_tables = (
        "13_familles.csv", "14_familles_amortissement.csv", "15_familles_analytique.csv",
        "16_lieux.csv", "18_immobilisations.csv", "20_documents.csv",
        "21_numeros_serie.csv", "22_plans_amortissement.csv",
        "23_ventilations_analytiques.csv", "26_dotations.csv",
        "27_cessions.csv", "28_historiques.csv", "29_virements_poste.csv",
    )
    tables = {}
    for nom in noms_tables:
        colonnes = CHAMPS_IMPORT.get(nom, FICHIERS_REQUIS.get(nom, ()))
        try:
            tables[nom] = _lire_table(racine, nom, colonnes)
        except ValidationError as exc:
            erreurs.append(str(exc))
    notes_path = racine / "19_bloc_notes.csv"
    if notes_path.is_file():
        try:
            _, tables["19_bloc_notes.csv"], _, _ = _lire_csv(notes_path, "auto")
        except (OSError, ErreurExportCSV) as exc:
            erreurs.append(f"19_bloc_notes.csv : {exc}")
    else:
        tables["19_bloc_notes.csv"] = []
    if erreurs:
        return resultat

    familles = {}
    for ligne in tables["13_familles.csv"]:
        code = _normaliser_code(ligne.get("FA_CodeFamille"))
        if code in familles:
            erreurs.append(f"Famille Sage dupliquée : {code}.")
        elif code:
            familles[code] = ligne

    lieux = {}
    for ligne in tables["16_lieux.csv"]:
        code = _normaliser_code(ligne.get("LI_No"))
        if code in lieux:
            erreurs.append(f"Numéro de lieu Sage dupliqué : {code}.")
        elif code:
            lieux[code] = ligne
    if erreurs:
        return resultat

    actifs = tables["18_immobilisations.csv"]
    resultat["immobilisations_source"] = len(actifs)
    codes_actifs = {_normaliser_code(ligne.get("IM_Code")) for ligne in actifs}
    if len(codes_actifs) != len(actifs) or "" in codes_actifs:
        erreurs.append("Les IM_Code doivent être renseignés et uniques dans le lot.")
    if erreurs:
        return resultat

    # IM_CodeRattache désigne l'immobilisation principale d'un bien secondaire.
    # Les lots peuvent être incrémentaux : un principal déjà importé dans le même
    # dossier Sage reste résolvable même s'il n'est pas répété dans le CSV courant.
    parents_par_code = {
        code: _normaliser_code(
            ((lien.donnees_source or {}).get("immobilisation") or {}).get("IM_CodeRattache")
        )
        for code, lien in liens_existants.items()
    }
    for ligne in actifs:
        parents_par_code[_normaliser_code(ligne.get("IM_Code"))] = _normaliser_code(
            ligne.get("IM_CodeRattache")
        )

    for code in sorted(codes_actifs):
        parent = parents_par_code.get(code, "")
        if parent and parent not in codes_actifs and parent not in liens_existants:
            erreurs.append(
                f"{code} : immobilisation principale Sage {parent} absente du lot "
                "et de l'historique de reprise de ce dossier."
            )
    if erreurs:
        return resultat

    erreurs_rattachement = set()
    for code in sorted(codes_actifs):
        courant = code
        visites = set()
        profondeur = 0
        while courant in parents_par_code and parents_par_code[courant]:
            if courant in visites:
                erreurs_rattachement.add(
                    f"{code} : cycle détecté dans les rattachements Sage autour de {courant}."
                )
                break
            visites.add(courant)
            parent_code = parents_par_code[courant]
            if parent_code not in parents_par_code:
                erreurs_rattachement.add(
                    f"{code} : chaîne de rattachement incomplète ; l'immobilisation "
                    f"principale Sage {parent_code} est absente du lot et de l'historique "
                    "de reprise de ce dossier."
                )
                break
            courant = parent_code
            profondeur += 1
            if profondeur > 10:
                erreurs_rattachement.add(
                    f"{code} : le rattachement Sage dépasse la limite de 10 niveaux."
                )
                break
    if erreurs_rattachement:
        erreurs.extend(sorted(erreurs_rattachement))
        return resultat

    plans_a_appliquer = []
    for ligne in actifs:
        code = _normaliser_code(ligne.get("IM_Code"))
        erreurs_bien = []
        famille_code = _normaliser_code(ligne.get("FA_CodeFamille"))
        famille = familles.get(famille_code)
        if not famille:
            erreurs_bien.append(f"famille inconnue : {famille_code or '(vide)'}")
        lieu_code = _normaliser_code(ligne.get("LI_No"))
        lieu = lieux.get(lieu_code)
        if not lieu:
            erreurs_bien.append(f"lieu inconnu : {lieu_code or '(vide)'}")
        code_rattache = _normaliser_code(ligne.get("IM_CodeRattache"))
        if code_rattache and code_rattache not in codes_actifs and code_rattache not in liens_existants:
            erreurs_bien.append(f"immobilisation principale absente du lot et de l'historique : {code_rattache}")

        try:
            type_immo = _entier(ligne.get("IM_TypeImmo"), f"{code} IM_TypeImmo", obligatoire=True)
            if type_immo != 0:
                erreurs_bien.append(
                    f"type d'origine {type_immo} non importable comme bien détenu (crédit-bail/location à traiter séparément)"
                )
            date_acquisition = _date_sage(ligne.get("IM_DateAcq"), f"{code} IM_DateAcq")
            date_service = _date_sage(ligne.get("IM_DateServ"), f"{code} IM_DateServ")
            if date_service < date_acquisition:
                erreurs_bien.append("date de mise en service antérieure à l'acquisition")
            valeur = _montant_entier(ligne.get("IM_ValAcq"), f"{code} IM_ValAcq", obligatoire=True)
            residuel = _montant_entier(ligne.get("IM_Residuel"), f"{code} IM_Residuel")
            residu_contrat = _montant_entier(ligne.get("IM_Residu"), f"{code} IM_Residu")
            if residu_contrat and residu_contrat != residuel:
                erreurs_bien.append(
                    "IM_Residu et IM_Residuel divergent ; la valeur résiduelle doit être clarifiée avant import"
                )
            if valeur <= 0:
                erreurs_bien.append("valeur d'acquisition non positive")
            if residuel < 0 or residuel > valeur:
                erreurs_bien.append("valeur résiduelle négative ou supérieure à la valeur d'acquisition")
        except ValidationError as exc:
            erreurs_bien.append(str(exc))
            date_acquisition = None
            date_service = None
            valeur = Decimal("0")
            residuel = Decimal("0")

        compte_immo_source = _normaliser_code(ligne.get("IM_CptImmo"))
        compte_immo = _resoudre_compte(
            compte_immo_source, "IMMOBILISATION", f"{code} compte d'immobilisation",
            correspondances, comptes, erreurs_bien,
        )

        designation = _normaliser_code(ligne.get("IM_Intitule"))
        if not designation:
            erreurs_bien.append("IM_Intitule vide")
        reference_serie = " / ".join(sorted({
            _normaliser_code(r.get("IM_NoSerie"))
            for r in _lignes_bien(tables, "21_numeros_serie.csv", code)
            if _normaliser_code(r.get("IM_NoSerie"))
        }))
        if len(reference_serie) > 100:
            erreurs_bien.append("les numéros de série cumulés dépassent 100 caractères")

        lieu_intitule = _normaliser_code(lieu.get("LI_Intitule")) if lieu else ""
        lieu_ville = _normaliser_code(lieu.get("LI_Ville")) if lieu else ""
        emplacement = " — ".join(part for part in (lieu_intitule, lieu_ville) if part) or lieu_code
        if len(emplacement) > 100:
            erreurs_bien.append("l'emplacement dépasse 100 caractères")

        immatriculation = _normaliser_code(ligne.get("IM_Immatriculation"))
        vehicule = None
        if immatriculation:
            correspondances_vehicule = list(
                Vehicule.objects.filter(immatriculation__iexact=immatriculation)[:2]
            )
            if len(correspondances_vehicule) != 1:
                erreurs_bien.append(
                    f"véhicule {immatriculation} absent ou ambigu dans le parc ERP"
                )
            else:
                vehicule = correspondances_vehicule[0]

        plans = _lignes_bien(tables, "22_plans_amortissement.csv", code)
        # Les plans et dotations historiques sont conservés, mais ne sont pas activés
        # tant que les soldes d'ouverture 2/28/29 ne sont pas rapprochés.
        compte_amortissement = None
        compte_dotation = None
        journal = None

        if erreurs_bien:
            erreurs.extend(f"{code} : {message}." for message in erreurs_bien)
            continue

        champs = {
            "designation": designation[:150],
            "reference_serie": reference_serie,
            "emplacement": emplacement,
            "date_acquisition": date_acquisition,
            "date_mise_en_service": date_service,
            "reprise_sage_a_rapprocher": True,
            "valeur_origine": valeur,
            "valeur_residuelle": residuel,
            "duree_mois": None,
            "mode_amortissement": Immobilisation.LINEAIRE,
            "compte_immobilisation": compte_immo,
            "compte_amortissement": None,
            "compte_dotation": None,
            "journal": None,
            "vehicule": vehicule,
        }
        try:
            Immobilisation(**champs).full_clean(validate_unique=False)
        except ValidationError as exc:
            erreurs.append(f"{code} : fiche ERP invalide : {exc}.")
            continue

        comptes_snapshot = {
            compte_immo_source,
            _normaliser_code(famille.get("FA_AEImmo")) if famille else "",
        }
        for indice in range(1, 15):
            comptes_snapshot.add(_normaliser_code(ligne.get(f"IM_Compte{indice:02d}")))
            if famille:
                comptes_snapshot.add(_normaliser_code(famille.get(f"FA_Compte{indice:02d}")))
        comptes_snapshot.discard("")
        comptes_snapshot = sorted(comptes_snapshot)
        instantane = {
            "immobilisation": ligne,
            "famille": famille or {},
            "famille_amortissement": [
                r for r in tables["14_familles_amortissement.csv"]
                if _normaliser_code(r.get("FA_CodeFamille")) == famille_code
            ],
            "famille_analytique": [
                r for r in tables["15_familles_analytique.csv"]
                if _normaliser_code(r.get("FA_CodeFamille")) == famille_code
            ],
            "lieu": lieu or {},
            "notes": _lignes_bien(tables, "19_bloc_notes.csv", code),
            "documents": _lignes_bien(tables, "20_documents.csv", code),
            "numeros_serie": _lignes_bien(tables, "21_numeros_serie.csv", code),
            "plans_amortissement": plans,
            "ventilations_analytiques": _lignes_bien(tables, "23_ventilations_analytiques.csv", code),
            "dotations": _lignes_bien(tables, "26_dotations.csv", code),
            "cessions": _lignes_bien(tables, "27_cessions.csv", code),
            "historiques": _lignes_bien(tables, "28_historiques.csv", code),
            "virements_poste": _lignes_bien(tables, "29_virements_poste.csv", code),
            "mapping_comptes": [
                correspondances[c] for c in comptes_snapshot if c in correspondances
            ],
            "configuration_amortissement_erp": "EN_ATTENTE_RAPPROCHEMENT_OUVERTURE",
            "version_importeur": 2,
        }
        empreinte_source = _empreinte(instantane)
        empreinte_erp = _empreinte_erp_champs(champs)
        lien = RepriseSageImmobilisation.objects.select_related(
            "immobilisation", "immobilisation__immobilisation_principale"
        ).filter(
            source_dossier=source_dossier, source_code=code,
        ).first()
        if lien:
            version_lien = int((lien.donnees_source or {}).get("version_importeur", 1))
            if _empreinte_erp_fiche(
                lien.immobilisation,
                inclure_rattachement=version_lien >= 2,
            ) != lien.empreinte_erp:
                action = "CONFLIT_FICHE_MODIFIEE_DANS_ERP"
                erreurs.append(
                    f"{code} : la fiche ERP a été modifiée depuis le dernier import ; résolution manuelle requise."
                )
            elif empreinte_source == lien.empreinte_source and version_lien >= 2:
                action = "DEJA_IMPORTEE"
            else:
                # Les liens de version 1 doivent être réécrits pour intégrer
                # le nouveau champ relationnel dans leur empreinte ERP.
                action = "MISE_A_JOUR"
        else:
            action = "CREATION"
        plans_a_appliquer.append({
            "source_code": code,
            "champs": champs,
            "instantane": instantane,
            "empreinte_source": empreinte_source,
            "empreinte_erp": empreinte_erp,
            "code_rattache": code_rattache,
            "action": action,
            "numero_erp": lien.immobilisation.numero if lien else "",
        })

    resultat["actions"] = [
        {
            "source_code": item["source_code"],
            "immobilisation_principale_source": item["code_rattache"] or None,
            "action": item["action"],
            "numero_erp": item["numero_erp"],
            "plans_conserves": len(item["instantane"]["plans_amortissement"]),
            "dotations_conservees": len(item["instantane"]["dotations"]),
            "historiques_conserves": len(item["instantane"]["historiques"]),
            "cessions_conservees": len(item["instantane"]["cessions"]),
        }
        for item in plans_a_appliquer
    ]
    if erreurs:
        resultat["erreurs"] = erreurs
        resultat["statut"] = "IMPORT_A_CORRIGER"
        return resultat

    resultat["crees"] = sum(item["action"] == "CREATION" for item in plans_a_appliquer)
    resultat["mises_a_jour"] = sum(item["action"] == "MISE_A_JOUR" for item in plans_a_appliquer)
    resultat["deja_importees"] = sum(item["action"] == "DEJA_IMPORTEE" for item in plans_a_appliquer)
    resultat["import_fiches_erp_autorise"] = True
    resultat["statut"] = "SIMULATION_PRETE"

    if not appliquer:
        return resultat

    champs_modifiables = [
        "designation", "reference_serie", "emplacement", "date_acquisition",
        "date_mise_en_service", "reprise_sage_a_rapprocher", "valeur_origine", "valeur_residuelle",
        "duree_mois", "mode_amortissement", "compte_immobilisation",
        "compte_amortissement", "compte_dotation", "journal", "vehicule",
        "modifie_le",
    ]
    crees = mis_a_jour = deja_importees = 0
    try:
        with transaction.atomic():
            for item in plans_a_appliquer:
                lien = RepriseSageImmobilisation.objects.select_for_update().select_related(
                    "immobilisation", "immobilisation__immobilisation_principale"
                ).filter(
                    source_dossier=source_dossier, source_code=item["source_code"],
                ).first()
                if lien:
                    fiche = lien.immobilisation
                    if _empreinte_erp_fiche(
                        fiche,
                        inclure_rattachement=int((lien.donnees_source or {}).get("version_importeur", 1)) >= 2,
                    ) != lien.empreinte_erp:
                        raise ValidationError(
                            f"{item['source_code']} : fiche ERP modifiée pendant l'import ; lot annulé."
                        )
                    version_lien = int((lien.donnees_source or {}).get("version_importeur", 1))
                    if item["empreinte_source"] == lien.empreinte_source and version_lien >= 2:
                        deja_importees += 1
                        continue
                    for nom, valeur in item["champs"].items():
                        setattr(fiche, nom, valeur)
                    fiche.full_clean(validate_unique=False)
                    fiche.save(update_fields=champs_modifiables)
                    lien.empreinte_source = item["empreinte_source"]
                    lien.empreinte_erp = _empreinte_erp_fiche(fiche)
                    lien.donnees_source = item["instantane"]
                    lien.save(update_fields=["empreinte_source", "empreinte_erp", "donnees_source", "modifie_le"])
                    mis_a_jour += 1
                else:
                    fiche = Immobilisation(**item["champs"])
                    fiche.full_clean(validate_unique=False)
                    fiche.save()
                    RepriseSageImmobilisation.objects.create(
                        source_dossier=source_dossier,
                        source_code=item["source_code"],
                        empreinte_source=item["empreinte_source"],
                        empreinte_erp=_empreinte_erp_fiche(fiche),
                        donnees_source=item["instantane"],
                        immobilisation=fiche,
                    )
                    crees += 1

            codes_a_verrouiller = {
                code
                for item in plans_a_appliquer
                for code in (item["source_code"], item["code_rattache"])
                if code
            }
            liens_par_code = {
                lien.source_code: lien
                for lien in RepriseSageImmobilisation.objects.select_for_update().select_related(
                    "immobilisation", "immobilisation__immobilisation_principale"
                ).filter(
                    source_dossier=source_dossier,
                    source_code__in=sorted(codes_a_verrouiller),
                )
            }
            rattachements_modifies = 0
            for item in plans_a_appliquer:
                lien = liens_par_code.get(item["source_code"])
                if lien is None:
                    raise ValidationError(
                        f"{item['source_code']} : lien de traçabilité absent après création du lot."
                    )
                code_parent = item["code_rattache"]
                lien_parent = liens_par_code.get(code_parent) if code_parent else None
                if code_parent and lien_parent is None:
                    raise ValidationError(
                        f"{item['source_code']} : immobilisation principale {code_parent} "
                        "non résolue dans le dossier source."
                    )
                fiche = lien.immobilisation
                parent_id = lien_parent.immobilisation_id if lien_parent else None
                if fiche.immobilisation_principale_id != parent_id:
                    fiche.immobilisation_principale = (
                        lien_parent.immobilisation if lien_parent else None
                    )
                    fiche.full_clean(validate_unique=False)
                    fiche.save(update_fields=["immobilisation_principale", "modifie_le"])
                    rattachements_modifies += 1
                empreinte_erp = _empreinte_erp_fiche(fiche)
                if lien.empreinte_erp != empreinte_erp:
                    lien.empreinte_erp = empreinte_erp
                    lien.save(update_fields=["empreinte_erp", "modifie_le"])
    except (IntegrityError, ValidationError) as exc:
        resultat["erreurs"] = [f"Import transactionnel annulé : {exc}"]
        resultat["import_fiches_erp_autorise"] = False
        resultat["statut"] = "IMPORT_ANNULE"
        resultat["crees"] = 0
        resultat["mises_a_jour"] = 0
        resultat["deja_importees"] = 0
        resultat["rattachements_modifies"] = 0
        return resultat

    resultat["crees"] = crees
    resultat["mises_a_jour"] = mis_a_jour
    resultat["deja_importees"] = deja_importees
    resultat["rattachements_modifies"] = rattachements_modifies
    resultat["statut"] = "IMPORT_FICHES_REUSSI"
    return resultat

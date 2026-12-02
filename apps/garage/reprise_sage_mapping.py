"""Validation explicite du mapping des comptes Sage vers le plan ERP.

Cette étape est une barrière de contrôle en lecture seule. Elle ne crée aucune
fiche d'immobilisation et n'autorise jamais l'import comptable.
"""
from pathlib import Path
import unicodedata

from .reprise_sage_csv import ErreurExportCSV, _lire_csv


CHAMPS_MAPPING_REQUIS = (
    "compte_source_sage",
    "compte_erp_cible",
    "role_comptable_a_valider",
    "validation",
)

ROLES_COMPTABLES = {
    "IMMOBILISATION",
    "AMORTISSEMENT",
    "DEPRECIATION",
    "DOTATION",
    "DOTATION_AMORTISSEMENT",
    "DOTATION_PROVISION",
    "DOTATION_PROVISION_EXPLOITATION",
    "DOTATION_PROVISION_FINANCIERE",
    "REPRISE_DEPRECIATION",
    "REPRISE_PROVISION_DEPRECIATION",
    "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION",
    "REPRISE_PROVISION_DEPRECIATION_FINANCIERE",
    "REPRISE_AMORTISSEMENT",
    "REPRISE_SUBVENTION",
    "REPRISE",
    "AUTRE",
}

# Les rôles 691/697 et 791/797 sont distincts ; les alias historiques restent liés à leur racine source.
PREFIXES_COMPTABLES = {
    "AMORTISSEMENT": ("28",),
    "DEPRECIATION": ("29",),
    "DOTATION": ("68",),
    "DOTATION_AMORTISSEMENT": ("68",),
    "DOTATION_PROVISION": ("69",),  # alias historique 691/697
    "DOTATION_PROVISION_EXPLOITATION": ("691",),
    "DOTATION_PROVISION_FINANCIERE": ("697",),
    "REPRISE": ("79",),
    "REPRISE_DEPRECIATION": ("791", "797"),
    "REPRISE_PROVISION_DEPRECIATION": ("791", "797"),
    "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION": ("791",),
    "REPRISE_PROVISION_DEPRECIATION_FINANCIERE": ("797",),
    "REPRISE_AMORTISSEMENT": ("798",),
    "REPRISE_SUBVENTION": ("799",),
}


def _normaliser(valeur):
    texte = unicodedata.normalize("NFKD", str(valeur or ""))
    return "".join(caractere for caractere in texte if not unicodedata.combining(caractere)).strip().upper()


def _prefixe_compatible(numero, role):
    if role == "IMMOBILISATION":
        return numero.startswith("2") and not numero.startswith(("28", "29"))
    prefixes = PREFIXES_COMPTABLES.get(role)
    return prefixes is None or numero.startswith(prefixes)




def role_source_compte(code: str) -> str | None:
    """Retourne le rôle comptable précis attendu pour la racine SYSCOHADA source."""
    code = str(code or "").strip().upper()
    if code.startswith("28"):
        return "AMORTISSEMENT"
    if code.startswith("29"):
        return "DEPRECIATION"
    if code.startswith("68"):
        return "DOTATION_AMORTISSEMENT"
    if code.startswith("691"):
        return "DOTATION_PROVISION_EXPLOITATION"
    if code.startswith("697"):
        return "DOTATION_PROVISION_FINANCIERE"
    if code.startswith("69"):
        return None  # sous-compte 69 non classé : revue manuelle obligatoire
    if code.startswith("791"):
        return "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION"
    if code.startswith("797"):
        return "REPRISE_PROVISION_DEPRECIATION_FINANCIERE"
    if code.startswith("798"):
        return "REPRISE_AMORTISSEMENT"
    if code.startswith("799"):
        return "REPRISE_SUBVENTION"
    if code.startswith("79"):
        return "REPRISE"
    if code.startswith("2"):
        return "IMMOBILISATION"
    return None


def roles_compatibles_source(code: str) -> set[str]:
    """Conserve les alias historiques non ambigus ou explicitement bornés."""
    role = role_source_compte(code)
    if role == "DOTATION_AMORTISSEMENT":
        return {role, "DOTATION"}
    if role in {
        "DOTATION_PROVISION_EXPLOITATION",
        "DOTATION_PROVISION_FINANCIERE",
    }:
        # L'ancien rôle 69 reste lisible, mais les nouveaux modèles sont précis.
        return {role, "DOTATION_PROVISION"}
    if role in {
        "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION",
        "REPRISE_PROVISION_DEPRECIATION_FINANCIERE",
    }:
        # Compatibilité explicite des anciens mappings 791/797.
        return {role, "REPRISE_DEPRECIATION", "REPRISE_PROVISION_DEPRECIATION"}
    return {role} if role else set()


def cible_compatible_source(source: str, cible: str, role: str) -> bool:
    """Lie la racine cible à la racine source, même avec un ancien alias."""
    role_source = role_source_compte(source)
    if role == "DOTATION":
        if role_source != "DOTATION_AMORTISSEMENT":
            return False
        role_cible = role_source
    elif role == "DOTATION_PROVISION":
        if role_source not in {
            "DOTATION_PROVISION_EXPLOITATION",
            "DOTATION_PROVISION_FINANCIERE",
        }:
            return False
        role_cible = role_source
    elif role in {"REPRISE_DEPRECIATION", "REPRISE_PROVISION_DEPRECIATION"}:
        if role_source not in {
            "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION",
            "REPRISE_PROVISION_DEPRECIATION_FINANCIERE",
        }:
            return False
        role_cible = role_source
    else:
        role_cible = role
    return _prefixe_compatible(cible, role_cible)


def auditer_mapping_comptes(rapport_mae, chemin_mapping, comptes_erp):
    """Contrôle un mapping rempli manuellement contre .MAE et le plan ERP actif.

    Chaque compte source issu du rapport .IMO, chaque compte de classe 2
    mouvementé et chaque compte 68/69/79 exporté dans le .MAE doit apparaître
    exactement une fois. Les comptes cibles peuvent être partagés par plusieurs sources, mais
    doivent exister et être actifs. Les rôles imposent les classes SYSCOHADA
    attendues ; AUTRE reste possible uniquement avec une approbation explicite.
    """
    erreurs = []
    avertissements = [
        "Contrôle de mapping en lecture seule : aucune fiche, dotation ou écriture n'est créée.",
        "Une validation du mapping ne vaut pas autorisation d'import ; l'importateur transactionnel reste désactivé.",
    ]
    resultat = {
        "source": "Mapping Sage 100 .IMO/.MAE vers le plan comptable ERP",
        "mode": "CONTROLE_MAPPING_LECTURE_SEULE",
        "lignes_mapping": 0,
        "comptes_sources_attendus": 0,
        "comptes_sources_valides": 0,
        "comptes_cibles_distincts": 0,
        "correspondances": [],
        "erreurs": erreurs,
        "avertissements": avertissements,
        "mapping_valide": False,
        "import_erp_autorise": False,
        "statut": "MAPPING_A_CORRIGER",
    }

    if not isinstance(rapport_mae, dict) or not rapport_mae.get("controle_source_ok"):
        erreurs.append("Le rapport .MAE doit être contrôlé sans erreur.")
    rapprochement = rapport_mae.get("rapprochement_immobilisations", {}) if isinstance(rapport_mae, dict) else {}
    if not rapprochement.get("effectue"):
        erreurs.append("Le rapport .MAE doit contenir le rapprochement d'un rapport .IMO contrôlé.")

    sources_imo = {
        str(code or "").strip()
        for code in rapprochement.get("comptes_sources", [])
        if str(code or "").strip()
    } if isinstance(rapprochement, dict) else set()
    soldes_mae = (
        rapport_mae.get("soldes", {}).get("par_compte", [])
        if isinstance(rapport_mae, dict) else []
    )
    # Le mapping doit couvrir les comptes réellement mouvementés du périmètre
    # classe 2 exporté par Sage, y compris 28 et 29, même s'ils ne sont pas
    # cités directement dans les fiches .IMO.
    sources_mouvements = {
        str(ligne.get("compte", "") or "").strip()
        for ligne in soldes_mae
        if isinstance(ligne, dict)
        and str(ligne.get("compte", "") or "").strip().startswith("2")
    }
    soldes_resultat = (
        rapport_mae.get("mouvements_comptes_resultat", {}).get("par_compte", [])
        if isinstance(rapport_mae, dict) else []
    )
    sources_mouvements_resultat = {
        str(ligne.get("compte", "") or "").strip()
        for ligne in soldes_resultat
        if isinstance(ligne, dict)
        and str(ligne.get("compte", "") or "").strip().startswith(("68", "69", "79"))
    }
    sources = sorted(sources_imo | sources_mouvements | sources_mouvements_resultat)
    resultat["comptes_sources_immobilisations"] = len(sources_imo)
    resultat["comptes_sources_mouvements"] = len(sources_mouvements)
    resultat["comptes_sources_mouvements_resultat"] = len(sources_mouvements_resultat)
    resultat["comptes_sources_attendus"] = len(sources)
    if not sources:
        erreurs.append(
            "Aucun compte source .IMO ni compte mouvementé de classe 2/28/29 ou 68/69/79 dans le rapport .MAE."
        )

    comptes_mae = {}
    if isinstance(rapport_mae, dict):
        comptes_mae = rapport_mae.get("comptes", {}).get("par_code", {}) or {}
    for code in sources:
        compte_source = comptes_mae.get(code)
        if compte_source is None:
            erreurs.append(f"Compte source Sage absent du plan .MAE : {code}.")
        elif str(compte_source.get("type", "")) != "0":
            erreurs.append(f"Compte source Sage non imputable (type Total) : {code}.")

    cibles = {}
    for compte in comptes_erp or []:
        numero = str(compte.get("numero", "") or "").strip()
        if numero:
            cibles[numero] = {
                "intitule": str(compte.get("intitule", "") or ""),
                "actif": bool(compte.get("actif", False)),
            }

    chemin = Path(chemin_mapping).expanduser()
    if not chemin.is_file():
        erreurs.append(f"Fichier de mapping absent : {chemin}.")
        resultat["erreurs"] = erreurs
        return resultat
    try:
        entetes, lignes, _, encodage = _lire_csv(chemin, "auto")
    except (OSError, ErreurExportCSV) as exc:
        erreurs.append(f"Fichier de mapping illisible : {exc}.")
        resultat["erreurs"] = erreurs
        return resultat

    manquantes = [champ for champ in CHAMPS_MAPPING_REQUIS if champ not in entetes]
    if manquantes:
        erreurs.append("Colonnes de mapping absentes : " + ", ".join(manquantes) + ".")
        resultat["erreurs"] = erreurs
        return resultat

    resultat["lignes_mapping"] = len(lignes)
    resultat["encodage_mapping"] = encodage
    sources_attendues = set(sources)
    sources_vues = set()
    cibles_utilisees = set()

    for index, ligne in enumerate(lignes, start=2):
        source = str(ligne.get("compte_source_sage", "") or "").strip()
        cible = str(ligne.get("compte_erp_cible", "") or "").strip()
        role = _normaliser(ligne.get("role_comptable_a_valider", ""))
        validation = _normaliser(ligne.get("validation", ""))

        if not source:
            erreurs.append(f"Mapping ligne {index} : compte_source_sage vide.")
            continue
        if source in sources_vues:
            erreurs.append(f"Mapping ligne {index} : compte source dupliqué {source}.")
            continue
        sources_vues.add(source)
        if source not in sources_attendues:
            erreurs.append(f"Mapping ligne {index} : compte source absent du périmètre .IMO/.MAE requis : {source}.")
        if not cible:
            erreurs.append(f"Mapping ligne {index} : compte_erp_cible obligatoire pour {source}.")
            continue
        if not cible.isdigit():
            erreurs.append(f"Mapping ligne {index} : compte ERP non numérique ({cible!r}).")
            continue
        compte_cible = cibles.get(cible)
        if compte_cible is None:
            erreurs.append(f"Mapping ligne {index} : compte ERP inexistant : {cible}.")
            continue
        if not compte_cible["actif"]:
            erreurs.append(f"Mapping ligne {index} : compte ERP inactif : {cible}.")
        if role not in ROLES_COMPTABLES:
            erreurs.append(
                f"Mapping ligne {index} : rôle invalide pour {source}; rôles admis : "
                + ", ".join(sorted(ROLES_COMPTABLES)) + "."
            )
        else:
            roles_attendus = roles_compatibles_source(source)
            if roles_attendus and role not in roles_attendus:
                role_principal = role_source_compte(source)
                ordre_roles = (
                    ([role_principal] if role_principal in roles_attendus else [])
                    + sorted(roles_attendus - {role_principal})
                )
                attendus = " ou ".join(ordre_roles)
                erreurs.append(
                    f"Mapping ligne {index} : rôle {role} incompatible avec {source}; "
                    f"rôle source attendu {attendus}."
                )
            role_source_precis = role_source_compte(source)
            if role == "DOTATION" and role_source_precis == "DOTATION_AMORTISSEMENT":
                avertissements.append(
                    f"Alias historique DOTATION utilisé pour {source}; "
                    "préférer DOTATION_AMORTISSEMENT."
                )
            if role == "DOTATION_PROVISION" and role_source_precis in {
                "DOTATION_PROVISION_EXPLOITATION",
                "DOTATION_PROVISION_FINANCIERE",
            }:
                avertissements.append(
                    f"Alias historique DOTATION_PROVISION utilisé pour {source}; "
                    f"préférer {role_source_precis}."
                )
            if role in {"REPRISE_DEPRECIATION", "REPRISE_PROVISION_DEPRECIATION"} and role_source_precis in {
                "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION",
                "REPRISE_PROVISION_DEPRECIATION_FINANCIERE",
            }:
                avertissements.append(
                    f"Alias historique {role} utilisé pour {source}; préférer {role_source_precis}."
                )
            if role != "AUTRE":
                if not _prefixe_compatible(source, role):
                    erreurs.append(f"Mapping ligne {index} : le rôle {role} ne correspond pas à la classe du compte Sage {source}.")
                if not cible_compatible_source(source, cible, role):
                    erreurs.append(f"Mapping ligne {index} : le compte ERP {cible} n'appartient pas à la classe attendue pour {role}.")
        if validation not in {"VALIDE", "APPROUVE"}:
            erreurs.append(
                f"Mapping ligne {index} : validation explicite VALIDE requise pour {source} "
                "(APPROUVE reste accepté pour les anciens fichiers)."
            )

        cibles_utilisees.add(cible)
        resultat["correspondances"].append({
            "compte_source_sage": source,
            "compte_erp_cible": cible,
            "intitule_erp": compte_cible["intitule"],
            "role": role,
            "validation": validation,
        })

    absents = sorted(sources_attendues - sources_vues)
    if absents:
        erreurs.append("Comptes sources sans correspondance : " + ", ".join(absents[:30]) + ".")
    resultat["comptes_sources_valides"] = len(sources_vues & sources_attendues)
    resultat["comptes_cibles_distincts"] = len(cibles_utilisees)
    resultat["mapping_valide"] = not erreurs and len(sources_vues) == len(sources_attendues)
    resultat["import_erp_autorise"] = False
    resultat["statut"] = "MAPPING_CONTROLE_A_VALIDER_PAR_EXPERT_COMPTABLE" if resultat["mapping_valide"] else "MAPPING_A_CORRIGER"
    return resultat

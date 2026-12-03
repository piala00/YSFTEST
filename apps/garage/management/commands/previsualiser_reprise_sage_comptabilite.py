"""Commande de pré-contrôle Sage 100 Comptabilité (.MAE), sans importation."""
import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.comptabilite.models import Compte
from apps.garage.reprise_sage_mae import (
    auditer_dossier_mae,
    generer_modele_mapping_comptes,
    valider_mapping_comptes,
)


def _lire_mapping_fourni(chemin: Path) -> list[dict]:
    """Lit le CSV rempli sans accepter de colonnes manquantes ou dupliquées."""
    try:
        with chemin.open("r", encoding="utf-8-sig", newline="") as flux:
            lecteur = csv.DictReader(flux, delimiter=";")
            if not lecteur.fieldnames:
                raise CommandError(f"Mapping vide ou sans en-tête : {chemin}")
            entetes = [str(nom or "").strip().lstrip("\ufeff") for nom in lecteur.fieldnames]
            if any(not nom for nom in entetes) or len(set(entetes)) != len(entetes):
                raise CommandError(f"En-têtes vides ou dupliqués dans le mapping : {chemin}")
            requis = {"compte_source_sage", "compte_erp_cible", "role_comptable_a_valider", "validation"}
            manquants = sorted(requis - set(entetes))
            if manquants:
                raise CommandError(
                    "Colonnes obligatoires absentes du mapping : " + ", ".join(manquants) + "."
                )
            lecteur.fieldnames = entetes
            lignes = []
            for numero, ligne in enumerate(lecteur, start=2):
                extras = ligne.pop(None, None)
                if extras and any(str(valeur or "").strip() for valeur in extras):
                    raise CommandError(f"Mapping ligne {numero} : colonnes supplémentaires.")
                normalisee = {
                    cle: str(valeur or "").strip()
                    for cle, valeur in ligne.items()
                    if cle is not None
                }
                if any(normalisee.values()):
                    lignes.append(normalisee)
            return lignes
    except CommandError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise CommandError(f"Mapping illisible : {chemin} : {exc}") from exc


class Command(BaseCommand):
    help = (
        "Contrôle les exports CSV Sage 100 Comptabilité (.MAE), rapproche les références .IMO "
        "et vérifie un mapping explicitement rempli contre le plan ERP. Lecture seule."
    )

    def add_arguments(self, parser):
        parser.add_argument("dossier", help="Répertoire contenant les CSV numérotés de l'export .MAE.")
        parser.add_argument(
            "--separateur",
            choices=("auto", "virgule", "point-virgule", "tabulation"),
            default="auto",
        )
        parser.add_argument("--rapport", help="Chemin facultatif du rapport JSON.")
        parser.add_argument(
            "--rapport-immobilisations",
            help="Rapport JSON issu de previsualiser_reprise_sage_immobilisations.",
        )
        parser.add_argument(
            "--mapping",
            help="Chemin facultatif du modèle CSV de correspondance (cibles laissées vides).",
        )
        parser.add_argument(
            "--mapping-fourni",
            help="CSV de mapping rempli et marqué VALIDE après revue humaine, à contrôler contre le plan ERP.",
        )

    def handle(self, *args, **options):
        separateur = {
            "auto": "auto",
            "virgule": ",",
            "point-virgule": ";",
            "tabulation": "\t",
        }[options["separateur"]]
        rapport_imo = None
        if options.get("rapport_immobilisations"):
            chemin_imo = Path(options["rapport_immobilisations"]).expanduser()
            try:
                rapport_imo = json.loads(chemin_imo.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CommandError(f"Rapport .IMO illisible : {chemin_imo} : {exc}") from exc

        rapport = auditer_dossier_mae(
            Path(options["dossier"]),
            separateur=separateur,
            rapport_immobilisations=rapport_imo,
        )

        mapping_fourni = Path(options["mapping_fourni"]).expanduser() if options.get("mapping_fourni") else None
        mapping_modele = Path(options["mapping"]).expanduser() if options.get("mapping") else None
        if mapping_fourni and mapping_modele and mapping_fourni.resolve() == mapping_modele.resolve():
            raise CommandError("Le CSV rempli et le modèle de sortie doivent être deux fichiers distincts.")

        resultat_mapping = None
        if mapping_fourni:
            lignes_mapping = _lire_mapping_fourni(mapping_fourni)
            try:
                comptes_erp = list(Compte.objects.values("numero", "intitule", "actif"))
            except DatabaseError as exc:
                raise CommandError(
                    "Impossible de lire le plan comptable ERP ; vérifiez la base Django migrée et sa connexion."
                ) from exc
            resultat_mapping = valider_mapping_comptes(rapport, lignes_mapping, comptes_erp)
            rapport["mapping_comptes"] = resultat_mapping

        if mapping_modele:
            lignes = generer_modele_mapping_comptes(rapport)
            champs = (
                "compte_source_sage", "intitule_source", "type_source", "nature_source",
                "role_source_suggere", "compte_erp_cible", "role_comptable_a_valider", "validation",
            )
            try:
                mapping_modele.parent.mkdir(parents=True, exist_ok=True)
                with mapping_modele.open("w", encoding="utf-8-sig", newline="") as flux:
                    ecrivain = csv.DictWriter(flux, fieldnames=champs, delimiter=";")
                    ecrivain.writeheader()
                    ecrivain.writerows(lignes)
            except OSError as exc:
                raise CommandError(f"Impossible d'écrire le modèle de mapping {mapping_modele} : {exc}") from exc

        contenu = json.dumps(rapport, ensure_ascii=False, indent=2) + "\n"
        if options.get("rapport"):
            destination = Path(options["rapport"]).expanduser()
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(contenu, encoding="utf-8")
            except OSError as exc:
                raise CommandError(f"Impossible d'écrire le rapport {destination} : {exc}") from exc
            self.stdout.write(self.style.SUCCESS(f"Rapport enregistré : {destination}"))
        self.stdout.write(contenu)

        if mapping_modele:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Modèle de mapping enregistré : {mapping_modele} ({len(lignes)} comptes)"
                )
            )
        if not rapport["controle_source_ok"]:
            raise CommandError("Export .MAE invalide : corrigez les erreurs listées dans le rapport.")

        if resultat_mapping is not None:
            if not resultat_mapping["mapping_valide"]:
                raise CommandError(
                    "Mapping Sage/ERP invalide : corrigez les erreurs listées dans mapping_comptes du rapport."
                )
            self.stdout.write(self.style.SUCCESS(
                "Mapping contrôlé contre le plan comptable ERP : "
                f"{resultat_mapping['nombre_comptes_mappes']}/{resultat_mapping['nombre_comptes_source']} comptes valides."
            ))
            self.stdout.write(self.style.WARNING(
                "Soldes sources ventilés par compte cible et EC_CType. Import ERP toujours interdit jusqu'au "
                "rapprochement avec les soldes ERP et à la validation métier. La colonne validation doit être VALIDE."
            ))
        else:
            self.stdout.write(self.style.WARNING(
                "Sources contrôlées. Import ERP toujours interdit : mapping SYSCOHADA, rapprochement des classes "
                "2/28/29 et 68/69/79, contreparties complètes et validation métier requis."
            ))

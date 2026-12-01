"""Commande de pré-contrôle Sage 100 Comptabilité (.MAE), sans importation."""
import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.comptabilite.models import Compte
from apps.garage.reprise_sage_mae import (
    auditer_dossier_mae,
    generer_modele_mapping_comptes,
    valider_mapping_comptes,
)


class Command(BaseCommand):
    help = (
        "Contrôle les exports CSV Sage 100 Comptabilité (.MAE), rapproche les "
        "références .IMO et vérifie un mapping explicitement rempli contre le plan ERP. "
        "Lecture seule : aucune écriture comptable."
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
            help="Chemin facultatif du modèle CSV de correspondance (cibles et rôles à renseigner).",
        )
        parser.add_argument(
            "--mapping-fourni",
            help="CSV de correspondance rempli par le responsable comptable, à contrôler contre le plan ERP.",
        )

    @staticmethod
    def _lire_mapping(chemin):
        colonnes_requises = {
            "compte_source_sage",
            "compte_erp_cible",
            "role_comptable_a_valider",
        }
        try:
            with chemin.open("r", encoding="utf-8-sig", newline="") as flux:
                extrait = flux.read(4096)
                flux.seek(0)
                try:
                    dialecte = csv.Sniffer().sniff(extrait, delimiters=";,\t")
                except csv.Error:
                    dialecte = csv.excel()
                    dialecte.delimiter = ";"
                lecteur = csv.DictReader(flux, dialect=dialecte)
                if not lecteur.fieldnames:
                    raise CommandError(f"Le mapping est vide ou sans en-tête : {chemin}")
                manquantes = sorted(colonnes_requises - set(lecteur.fieldnames))
                if manquantes:
                    raise CommandError(
                        "Colonnes obligatoires absentes du mapping : " + ", ".join(manquantes) + "."
                    )
                return list(lecteur)
        except (OSError, UnicodeError, csv.Error) as exc:
            raise CommandError(f"Mapping CSV illisible : {chemin} : {exc}") from exc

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

        chemin_mapping_fourni = (
            Path(options["mapping_fourni"]).expanduser()
            if options.get("mapping_fourni") else None
        )
        chemin_modele = (
            Path(options["mapping"]).expanduser()
            if options.get("mapping") else None
        )
        if chemin_mapping_fourni and chemin_modele:
            if chemin_mapping_fourni.resolve() == chemin_modele.resolve():
                raise CommandError("--mapping et --mapping-fourni doivent désigner deux fichiers différents.")

        resultat_mapping = None
        if chemin_mapping_fourni:
            lignes_mapping = self._lire_mapping(chemin_mapping_fourni)
            comptes_erp = (
                list(Compte.objects.values("numero", "intitule", "actif"))
                if rapport["controle_source_ok"] else []
            )
            resultat_mapping = valider_mapping_comptes(
                rapport,
                lignes_mapping,
                comptes_erp,
            )
            rapport["mapping_comptes"] = resultat_mapping

        contenu = json.dumps(rapport, ensure_ascii=False, indent=2) + "\n"
        self.stdout.write(contenu)

        if options.get("rapport"):
            destination = Path(options["rapport"]).expanduser()
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(contenu, encoding="utf-8")
            except OSError as exc:
                raise CommandError(f"Impossible d'écrire le rapport {destination} : {exc}") from exc
            self.stdout.write(self.style.SUCCESS(f"Rapport enregistré : {destination}"))

        if chemin_modele:
            lignes = generer_modele_mapping_comptes(rapport)
            champs = (
                "compte_source_sage", "intitule_source", "type_source", "nature_source",
                "role_source_suggere", "compte_erp_cible", "role_comptable_a_valider", "validation",
            )
            try:
                chemin_modele.parent.mkdir(parents=True, exist_ok=True)
                with chemin_modele.open("w", encoding="utf-8-sig", newline="") as flux:
                    ecrivain = csv.DictWriter(flux, fieldnames=champs, delimiter=";")
                    ecrivain.writeheader()
                    ecrivain.writerows(lignes)
            except OSError as exc:
                raise CommandError(f"Impossible d'écrire le modèle de mapping {chemin_modele} : {exc}") from exc
            self.stdout.write(self.style.SUCCESS(
                f"Modèle de mapping enregistré : {chemin_modele} ({len(lignes)} comptes)"
            ))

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
                "rapprochement avec les soldes ERP et à la validation métier."
            ))
        else:
            self.stdout.write(self.style.WARNING(
                "Sources contrôlées. Import ERP toujours interdit : mapping SYSCOHADA, rapprochement des classes 2/28 "
                "et validation métier requis."
            ))

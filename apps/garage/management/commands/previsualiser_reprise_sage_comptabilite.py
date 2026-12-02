"""Commande de pré-contrôle Sage 100 Comptabilité (.MAE), sans importation."""
import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.garage.reprise_sage_mae import auditer_dossier_mae, generer_modele_mapping_comptes


class Command(BaseCommand):
    help = (
        "Contrôle les exports CSV Sage 100 Comptabilité (.MAE), rapproche les "
        "références .IMO et produit un modèle de mapping vide. Lecture seule."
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
            help="Chemin facultatif du modèle CSV de correspondance des comptes (cibles laissées vides).",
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

        if options.get("mapping"):
            destination = Path(options["mapping"]).expanduser()
            lignes = generer_modele_mapping_comptes(rapport)
            champs = (
                "compte_source_sage", "intitule_source", "type_source", "nature_source",
                "compte_erp_cible", "role_comptable_a_valider", "validation",
            )
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("w", encoding="utf-8-sig", newline="") as flux:
                    ecrivain = csv.DictWriter(flux, fieldnames=champs, delimiter=";")
                    ecrivain.writeheader()
                    ecrivain.writerows(lignes)
            except OSError as exc:
                raise CommandError(f"Impossible d'écrire le modèle de mapping {destination} : {exc}") from exc
            self.stdout.write(self.style.SUCCESS(f"Modèle de mapping enregistré : {destination} ({len(lignes)} comptes)"))

        if not rapport["controle_source_ok"]:
            raise CommandError("Export .MAE invalide : corrigez les erreurs listées dans le rapport.")

        self.stdout.write(self.style.WARNING(
            "Sources contrôlées. Import ERP toujours interdit : mapping SYSCOHADA, rapprochement des classes "
            "2/28/29 et 68/69/79, contreparties complètes et validation métier requis."
        ))

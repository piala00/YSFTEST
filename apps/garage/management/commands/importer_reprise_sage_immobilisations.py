"""Importe les fiches Sage .IMO après contrôle .MAE et mapping approuvé."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.garage.reprise_sage_import import importer_immobilisations_sage


class Command(BaseCommand):
    help = (
        "Prévisualise ou importe transactionnellement les fiches Sage .IMO. "
        "Aucune écriture comptable ni dotation historique n'est créée."
    )

    def add_arguments(self, parser):
        parser.add_argument("dossier_imo", help="Répertoire des CSV .IMO.")
        parser.add_argument("rapport_imo", help="Rapport JSON issu de previsualiser_reprise_sage_immobilisations.")
        parser.add_argument("rapport_mae", help="Rapport JSON issu de previsualiser_reprise_sage_comptabilite.")
        parser.add_argument("mapping", help="CSV des comptes Sage vers ERP, explicitement approuvé.")
        parser.add_argument("--source-dossier", required=True, help="Identifiant stable du dossier Sage source.")
        parser.add_argument(
            "--appliquer",
            action="store_true",
            help="Applique le lot après prévalidation complète ; sans cette option, aucune fiche n'est créée.",
        )
        parser.add_argument("--rapport", help="Chemin facultatif du rapport JSON.")

    def handle(self, *args, **options):
        rapports = {}
        for cle in ("rapport_imo", "rapport_mae"):
            chemin = Path(options[cle]).expanduser()
            try:
                rapports[cle] = json.loads(chemin.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CommandError(f"Rapport {cle} illisible : {chemin} : {exc}") from exc

        resultat = importer_immobilisations_sage(
            options["dossier_imo"],
            rapports["rapport_imo"],
            rapports["rapport_mae"],
            options["mapping"],
            options["source_dossier"],
            appliquer=options["appliquer"],
        )
        contenu = json.dumps(resultat, ensure_ascii=False, indent=2) + "\n"
        self.stdout.write(contenu)

        if options.get("rapport"):
            destination = Path(options["rapport"]).expanduser()
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(contenu, encoding="utf-8")
            except OSError as exc:
                raise CommandError(f"Impossible d'écrire le rapport {destination} : {exc}") from exc

        if resultat["erreurs"]:
            raise CommandError("Import Sage immobilisations refusé ou annulé ; aucune écriture partielle conservée.")
        if options["appliquer"]:
            self.stdout.write(self.style.SUCCESS(
                "Fiches et liens source importés. Les écritures et dotations comptables restent à rapprocher séparément."
            ))
        else:
            self.stdout.write(self.style.WARNING(
                "Simulation prête : aucune fiche ni aucun lien ERP n'a été créé. Ajouter --appliquer après validation."
            ))

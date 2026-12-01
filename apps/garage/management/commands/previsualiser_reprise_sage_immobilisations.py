"""Prévisualise un export Sage 100 Immobilisations sans écrire dans l'ERP."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.garage.reprise_sage_csv import auditer_dossier


class Command(BaseCommand):
    help = (
        "Contrôle les CSV du parc Sage 100 Immobilisations (.IMO). "
        "Lecture seule : aucune importation ni écriture comptable."
    )

    def add_arguments(self, parser):
        parser.add_argument("dossier", help="Répertoire contenant les CSV numérotés de l'export Sage.")
        parser.add_argument(
            "--separateur",
            choices=("auto", "virgule", "point-virgule", "tabulation"),
            default="auto",
            help="Séparateur CSV ; auto détecte virgule, point-virgule ou tabulation.",
        )
        parser.add_argument(
            "--rapport",
            help="Chemin facultatif d'un rapport JSON à enregistrer en UTF-8.",
        )

    def handle(self, *args, **options):
        separateur = {
            "auto": "auto",
            "virgule": ",",
            "point-virgule": ";",
            "tabulation": "\t",
        }[options["separateur"]]
        rapport = auditer_dossier(Path(options["dossier"]), separateur=separateur)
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

        if not rapport["controle_source_ok"]:
            raise CommandError("Export Sage invalide : corrigez les erreurs listées dans le rapport.")

        self.stdout.write(self.style.WARNING(
            "Source contrôlée. Import ERP toujours interdit à ce stade : mapping .MAE et rapprochement 2/28 requis."
        ))

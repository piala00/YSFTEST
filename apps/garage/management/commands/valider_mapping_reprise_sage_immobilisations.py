"""Contrôle un mapping Sage explicite contre le plan comptable ERP."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.comptabilite.models import Compte
from apps.garage.reprise_sage_mapping import auditer_mapping_comptes


class Command(BaseCommand):
    help = (
        "Valide en lecture seule le mapping des comptes Sage .IMO/.MAE vers le plan ERP. "
        "Ne réalise aucune importation."
    )

    def add_arguments(self, parser):
        parser.add_argument("rapport_mae", help="Rapport JSON issu de previsualiser_reprise_sage_comptabilite.")
        parser.add_argument("mapping", help="CSV de mapping complété et approuvé.")
        parser.add_argument("--rapport", help="Chemin facultatif du résultat JSON.")

    def handle(self, *args, **options):
        chemin_rapport = Path(options["rapport_mae"]).expanduser()
        try:
            rapport_mae = json.loads(chemin_rapport.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CommandError(f"Rapport .MAE illisible : {chemin_rapport} : {exc}") from exc

        comptes_erp = list(Compte.objects.values("numero", "intitule", "actif"))
        resultat = auditer_mapping_comptes(rapport_mae, options["mapping"], comptes_erp)
        contenu = json.dumps(resultat, ensure_ascii=False, indent=2) + "\n"
        self.stdout.write(contenu)

        if options.get("rapport"):
            destination = Path(options["rapport"]).expanduser()
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(contenu, encoding="utf-8")
            except OSError as exc:
                raise CommandError(f"Impossible d'écrire le rapport {destination} : {exc}") from exc
            self.stdout.write(self.style.SUCCESS(f"Rapport de mapping enregistré : {destination}"))

        if not resultat["mapping_valide"]:
            raise CommandError("Mapping Sage invalide : corrigez les erreurs listées dans le rapport.")
        self.stdout.write(self.style.WARNING(
            "Mapping complet et comptes ERP vérifiés. Import toujours désactivé : "
            "rapprochement 2/28/29 et validation métier restent requis."
        ))

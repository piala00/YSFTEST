"""Tests Django du point d'entrée de prévisualisation Sage (sans base de données)."""
import csv
import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from apps.garage.reprise_sage_csv import FICHIERS_REQUIS


class CommandePrevisualisationSageTests(SimpleTestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.dossier = Path(self.temporaire.name)
        for nom, colonnes in FICHIERS_REQUIS.items():
            lignes = []
            if nom == "13_familles.csv":
                lignes = [{"FA_CodeFamille": "MATERIEL", "FA_Compte01": "244"}]
            elif nom == "18_immobilisations.csv":
                lignes = [{
                    "IM_Code": "BUS-001", "IM_Intitule": "Autocar", "FA_CodeFamille": "MATERIEL",
                    "LI_No": "", "IM_ValAcq": "1000000", "IM_CptImmo": "245",
                }]
            with (self.dossier / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=list(colonnes), delimiter=";")
                ecrivain.writeheader()
                ecrivain.writerows(lignes)

    def tearDown(self):
        self.temporaire.cleanup()

    def test_commande_est_enregistree_et_confirme_le_mode_lecture_seule(self):
        sortie = StringIO()

        call_command("previsualiser_reprise_sage_immobilisations", str(self.dossier), stdout=sortie)

        rapport, _ = json.JSONDecoder().raw_decode(sortie.getvalue())
        self.assertTrue(rapport["controle_source_ok"])
        self.assertFalse(rapport["import_erp_autorise"])
        self.assertEqual(rapport["immobilisations"], 1)

    def test_commande_refuse_un_export_incomplet(self):
        (self.dossier / "27_cessions.csv").unlink()

        with self.assertRaises(CommandError):
            call_command("previsualiser_reprise_sage_immobilisations", str(self.dossier), stdout=StringIO())

    def test_commande_ecrit_un_rapport_json_sans_modifier_les_csv(self):
        rapport_path = self.dossier / "rapport" / "audit.json"
        sortie = StringIO()

        call_command(
            "previsualiser_reprise_sage_immobilisations", str(self.dossier),
            rapport=str(rapport_path), stdout=sortie,
        )

        rapport = json.loads(rapport_path.read_text(encoding="utf-8"))
        self.assertTrue(rapport["controle_source_ok"])
        self.assertFalse(rapport["import_erp_autorise"])
        self.assertTrue((self.dossier / "18_immobilisations.csv").is_file())

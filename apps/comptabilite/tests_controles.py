"""Contrôles de clôture : tous exécutables, et chaque anomalie provoquée est détectée."""
import datetime

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .controles import executer
from .models import Compte, Ecriture, Journal
from .services import creer_ecriture

DEBUT, FIN = datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)


class ControlesClotureTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)
        cls.c = {n: Compte.objects.get_or_create(numero=n, defaults={"intitule": n})[0]
                 for n in ("5711000", "4711000", "6222000", "1011000")}

    def statuts(self):
        return {l["titre"]: l["statut"] for g in executer(DEBUT, FIN)["groupes"] for l in g["lignes"]}

    def test_dossier_neuf_tout_est_executable(self):
        statuts = self.statuts()
        self.assertNotIn("erreur", statuts.values(), statuts)
        self.assertEqual(statuts["Écritures au brouillard"], "ok")
        self.assertEqual(statuts["Total des débits = total des crédits"], "ok")

    def test_anomalies_detectees(self):
        od = Journal.objects.get(code="OD")
        jour = datetime.date(2026, 3, 1)
        creer_ecriture(od, jour, "Loyer payé en trop", [{"compte": self.c["6222000"], "debit": 1000},
                                                        {"compte": self.c["5711000"], "credit": 1000}])     # caisse négative
        creer_ecriture(od, jour, "À reclasser", [{"compte": self.c["4711000"], "debit": 500},
                                                 {"compte": self.c["1011000"], "credit": 500}])
        creer_ecriture(od, jour, "Brouillon", [{"compte": self.c["6222000"], "debit": 10},
                                               {"compte": self.c["1011000"], "credit": 10}], valider=False)
        statuts = self.statuts()
        self.assertEqual(statuts["Caisses jamais créditrices"], "anomalie")
        self.assertEqual(statuts["Compte d'attente (471) soldé"], "anomalie")
        self.assertEqual(statuts["Écritures au brouillard"], "anomalie")
        self.assertEqual(executer(DEBUT, FIN)["anomalies"], 3)

    def test_ecran(self):
        self.client.force_login(get_user_model().objects.create_superuser("chef", "", "Chef-2026x"))
        page = self.client.get(reverse("comptabilite:controles_cloture") + "?seul=1")
        self.assertContains(page, "Contrôles de clôture")
        self.assertContains(page, "Conforme")
        self.assertNotContains(page, "Contrôle impossible")

    def test_exports_csv_et_xlsx_conservent_periode_et_anomalies(self):
        import csv
        from io import BytesIO, StringIO

        from openpyxl import load_workbook

        od = Journal.objects.get(code="OD")
        creer_ecriture(od, datetime.date(2026, 3, 1), "À reclasser avant clôture", [
            {"compte": self.c["4711000"], "debit": 500},
            {"compte": self.c["1011000"], "credit": 500},
        ])
        nombre_ecritures = Ecriture.objects.count()
        self.client.force_login(get_user_model().objects.create_superuser("chef-export", "", "Chef-Export-2026x"))
        url = reverse("comptabilite:controles_cloture")
        page = self.client.get(url, {"du": DEBUT.isoformat(), "au": FIN.isoformat()})
        self.assertContains(page, "Exporter CSV")
        self.assertContains(page, "Exporter Excel")
        html = page.content.decode("utf-8")
        self.assertIn("du=2026-01-01", html)
        self.assertIn("au=2026-12-31", html)
        self.assertIn("export=csv", html)
        self.assertIn("export=xlsx", html)

        csv_reponse = self.client.get(url, {
            "du": DEBUT.isoformat(), "au": FIN.isoformat(), "export": "csv",
        })
        self.assertEqual(csv_reponse.status_code, 200)
        self.assertTrue(csv_reponse["Content-Disposition"].endswith('.csv"'))
        lignes_csv = list(csv.reader(StringIO(csv_reponse.content.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(lignes_csv[0], ["Groupe", "Contrôle", "Résultat", "Valeur", "Explication"])
        anomalie_csv = next(l for l in lignes_csv[1:] if l[1] == "Compte d'attente (471) soldé")
        self.assertEqual(anomalie_csv[2], "À corriger")
        self.assertEqual(anomalie_csv[3], "500")

        xlsx_reponse = self.client.get(url, {
            "du": DEBUT.isoformat(), "au": FIN.isoformat(), "export": "xlsx",
        })
        self.assertEqual(xlsx_reponse.status_code, 200)
        self.assertTrue(xlsx_reponse["Content-Disposition"].endswith('.xlsx"'))
        classeur = load_workbook(BytesIO(xlsx_reponse.content), read_only=True, data_only=True)
        self.assertEqual(classeur.sheetnames, ["Données", "Critères"])
        donnees = list(classeur["Données"].values)
        self.assertEqual(donnees[0], ("Groupe", "Contrôle", "Résultat", "Valeur", "Explication"))
        anomalie_xlsx = next(l for l in donnees[1:] if l[1] == "Compte d'attente (471) soldé")
        self.assertEqual(anomalie_xlsx[2], "À corriger")
        self.assertEqual(anomalie_xlsx[3], "500")
        criteres = dict(list(classeur["Critères"].values)[1:])
        self.assertEqual(criteres["Période du"], DEBUT.isoformat())
        self.assertEqual(criteres["Période au"], FIN.isoformat())
        classeur.close()

        # Les exports sont strictement en lecture seule : aucun mouvement comptable ajouté.
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)

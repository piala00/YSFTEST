"""Tests hors base de l'audit des exports Sage 100 Immobilisations."""
import csv
import tempfile
import unittest
from pathlib import Path

from apps.garage.reprise_sage_csv import FICHIERS_REQUIS, auditer_dossier


class PrevisualisationRepriseSageTests(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.dossier = Path(self.temporaire.name)
        self.tables = {nom: [] for nom in FICHIERS_REQUIS}
        self._ecrire_tous()

    def tearDown(self):
        self.temporaire.cleanup()

    def _ecrire_tous(self, separateur=";"):
        for nom, colonnes in FICHIERS_REQUIS.items():
            with (self.dossier / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=list(colonnes), delimiter=separateur)
                ecrivain.writeheader()
                ecrivain.writerows(self.tables[nom])

    def _ligne(self, fichier, **valeurs):
        self.tables[fichier].append(valeurs)
        self._ecrire_tous()

    def test_source_valide_reste_en_previsualisation_sans_autoriser_import(self):
        self._ligne(
            "13_familles.csv", FA_CodeFamille="MATERIEL", FA_AEImmo="245",
            FA_Compte01="2845", FA_Compte02="6811",
        )
        self._ligne("16_lieux.csv", LI_No="1")
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar", FA_CodeFamille="MATERIEL",
            LI_No="1", IM_ValAcq="12500000", IM_CptImmo="245", IM_Compte01="2845",
        )
        self._ligne("22_plans_amortissement.csv", IM_Code="BUS-001", IA_TypeAmo="ECONOMIQUE", IA_Annee="2024", IA_Taux="20")
        self._ligne("22_plans_amortissement.csv", IM_Code="BUS-001", IA_TypeAmo="FISCAL", IA_Annee="2024", IA_Taux="25")
        self._ligne("22_plans_amortissement.csv", IM_Code="BUS-001", IA_TypeAmo="IFRS", IA_Annee="2024", IA_Taux="20")
        self._ligne(
            "15_familles_analytique.csv", FA_CodeFamille="MATERIEL", FN_Indice="1",
            N_Analytique="3", CA_Num="GARAGE", FN_TRepart="0", FN_VRepart="100",
        )
        self._ligne(
            "23_ventilations_analytiques.csv", IM_Code="BUS-001", IL_indice="1",
            N_Analytique="2", CA_Num="VEHICULE", IL_TRepart="0", IL_VRepart="100",
        )
        self._ligne(
            "26_dotations.csv", IM_Code="BUS-001", DO_TypeAmo="ECONOMIQUE", DO_DebutExo="2024-01-01",
            DO_FinExo="2024-12-31", DO_Etat="1", DO_EtatOrig="1", DO_Dotation="2500000",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertFalse(rapport["import_erp_autorise"])
        self.assertEqual(rapport["statut"], "SOURCE_CONTROLEE_RECONCILIATION_REQUISE")
        self.assertEqual(rapport["immobilisations"], 1)
        self.assertEqual(rapport["plans"]["types_distincts"], ["ECONOMIQUE", "FISCAL", "IFRS"])
        self.assertEqual(rapport["totaux_source_fcfa"]["valeur_origine_brute"], "12500000")
        self.assertEqual(rapport["totaux_source_fcfa"]["dotations_tous_plans_brutes_non_comparables"], "2500000")
        self.assertIn("245", rapport["comptes_sources"])  # FA_AEImmo : valeur d'immobilisation
        self.assertIn("2845", rapport["comptes_sources"])  # FA_Compte01 : amortissement économique
        self.assertIn("6811", rapport["comptes_sources"])  # FA_Compte02 : dotation économique
        self.assertEqual(
            rapport["sections_analytiques_par_plan"],
            [
                {"N_Analytique": "2", "CA_Num": "VEHICULE"},
                {"N_Analytique": "3", "CA_Num": "GARAGE"},
            ],
        )

    def test_compte_famille_est_signale_comme_candidat_sans_affectation_automatique(self):
        self._ligne("13_familles.csv", FA_CodeFamille="MATERIEL", FA_AEImmo="245")
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-SANS-COMPTE", IM_Intitule="Autocar",
            FA_CodeFamille="MATERIEL", LI_No="", IM_ValAcq="12500000", IM_CptImmo="",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertEqual(rapport["immobilisations_sans_compte_immo"], 1)
        self.assertEqual(rapport["valeur_origine_par_compte_immo"], {})
        self.assertEqual(
            rapport["valeur_origine_par_compte_famille_a_confirmer"],
            {"245": {"immobilisations": 1, "valeur_origine_fcfa": "12500000"}},
        )
        resolution = rapport["resolution_comptes_immo"]
        self.assertEqual(resolution["compte_individuel_absent_avec_defaut_famille"], 1)
        self.assertEqual(resolution["exemples_a_confirmer"][0]["compte_famille_propose"], "245")
        self.assertTrue(any("Aucune affectation automatique" in erreur for erreur in rapport["erreurs"]))

    def test_compte_individuel_prime_sur_compte_par_defaut_de_famille(self):
        self._ligne("13_familles.csv", FA_CodeFamille="MATERIEL", FA_AEImmo="245")
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-OVERRIDE", IM_Intitule="Autocar",
            FA_CodeFamille="MATERIEL", LI_No="", IM_ValAcq="12500000", IM_CptImmo="246",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(
            rapport["valeur_origine_par_compte_immo"],
            {"246": {"immobilisations": 1, "valeur_origine_fcfa": "12500000"}},
        )
        self.assertEqual(rapport["valeur_origine_par_compte_famille_a_confirmer"], {})
        self.assertEqual(rapport["resolution_comptes_immo"]["compte_individuel_renseigne"], 1)

    def test_famille_dupliquee_ne_fournit_pas_de_compte_candidat(self):
        self._ligne("13_familles.csv", FA_CodeFamille="MATERIEL", FA_AEImmo="245")
        self._ligne("13_familles.csv", FA_CodeFamille="MATERIEL", FA_AEImmo="247")
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-AMBIGU", IM_Intitule="Autocar",
            FA_CodeFamille="MATERIEL", LI_No="", IM_ValAcq="100", IM_CptImmo="",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertEqual(rapport["valeur_origine_par_compte_famille_a_confirmer"], {})
        self.assertTrue(any("FA_CodeFamille dupliqués" in erreur for erreur in rapport["erreurs"]))
        self.assertEqual(
            rapport["resolution_comptes_immo"]["compte_individuel_absent_sans_defaut_famille"],
            1,
        )

    def test_fa_aeimmo_est_une_colonne_requise_du_referentiel_familles(self):
        colonnes = [c for c in FICHIERS_REQUIS["13_familles.csv"] if c != "FA_AEImmo"]
        with (self.dossier / "13_familles.csv").open("w", encoding="utf-8-sig", newline="") as flux:
            ecrivain = csv.DictWriter(flux, fieldnames=colonnes, delimiter=";")
            ecrivain.writeheader()
            ecrivain.writerow({"FA_CodeFamille": "MATERIEL"})

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("FA_AEImmo" in erreur for erreur in rapport["erreurs"]))

    def test_famille_lieu_et_mouvements_orphelins_sont_signales(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar", FA_CodeFamille="ABSENTE",
            LI_No="999", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne("14_familles_amortissement.csv", FA_CodeFamille="FAMILLE_ABSENTE", FM_TypeAmo="ECONOMIQUE", FM_Annee="2024", FM_Taux="20")
        self._ligne("22_plans_amortissement.csv", IM_Code="INCONNU", IA_TypeAmo="ECONOMIQUE", IA_Annee="2024", IA_Taux="20")

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        texte = "\n".join(rapport["erreurs"])
        self.assertIn("familles inconnues", texte)
        self.assertIn("lieux inconnus", texte)
        self.assertIn("22_plans_amortissement.csv", texte)
        self.assertIn("14_familles_amortissement.csv", texte)

    def test_codes_immobilisation_dupliques_sont_refuses(self):
        ligne = {
            "IM_Code": "BUS-001", "IM_Intitule": "Autocar", "FA_CodeFamille": "",
            "LI_No": "", "IM_ValAcq": "100", "IM_CptImmo": "245",
        }
        self._ligne("18_immobilisations.csv", **ligne)
        self._ligne("18_immobilisations.csv", **ligne)

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("IM_Code dupliqués" in erreur for erreur in rapport["erreurs"]))

    def test_dotation_simulee_etat_20_est_refusee(self):
        self._ligne("18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar", FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245")
        self._ligne(
            "26_dotations.csv", IM_Code="BUS-001", DO_TypeAmo="ECONOMIQUE", DO_DebutExo="2024-01-01",
            DO_FinExo="2024-12-31", DO_Etat="20", DO_EtatOrig="1", DO_Dotation="2500000",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertEqual(rapport["dotations"]["simulations_detectees"], 1)
        self.assertTrue(any("dotation(s) simulée(s)" in erreur for erreur in rapport["erreurs"]))

    def test_fichier_requis_absent_est_signale(self):
        (self.dossier / "27_cessions.csv").unlink()

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("27_cessions.csv" in erreur for erreur in rapport["erreurs"]))

    def test_schema_incompatible_est_signale_sans_tenter_un_mapping(self):
        chemin = self.dossier / "18_immobilisations.csv"
        with chemin.open("w", encoding="utf-8", newline="") as flux:
            ecrivain = csv.writer(flux, delimiter=";")
            ecrivain.writerow(["Code", "Intitule", "Valeur"])

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("IM_Code" in erreur and "colonnes requises absentes" in erreur for erreur in rapport["erreurs"]))

    def test_delimiteur_tabulation_est_detecte(self):
        self._ligne("13_familles.csv", FA_CodeFamille="MATERIEL", FA_Compte01="244")
        self._ligne("18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar", FA_CodeFamille="MATERIEL", LI_No="", IM_ValAcq="100", IM_CptImmo="245")
        self._ecrire_tous(separateur="\t")

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(rapport["fichiers"]["13_familles.csv"]["separateur"], "TAB")

    def test_export_utf16_avec_bom_est_lu(self):
        self._ligne("13_familles.csv", FA_CodeFamille="MATERIEL", FA_Compte01="244")
        self._ligne("18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar", FA_CodeFamille="MATERIEL", LI_No="", IM_ValAcq="100", IM_CptImmo="245")
        for nom, colonnes in FICHIERS_REQUIS.items():
            with (self.dossier / nom).open("w", encoding="utf-16", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=list(colonnes), delimiter=";")
                ecrivain.writeheader()
                ecrivain.writerows(self.tables[nom])

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(rapport["fichiers"]["18_immobilisations.csv"]["encodage"], "utf-16")

    def test_montants_francais_et_anglo_saxons_sont_sommes_sans_perte(self):
        self._ligne("18_immobilisations.csv", IM_Code="A", IM_Intitule="A", FA_CodeFamille="", LI_No="", IM_ValAcq="1.250.000,50", IM_CptImmo="245")
        self._ligne("18_immobilisations.csv", IM_Code="B", IM_Intitule="B", FA_CodeFamille="", LI_No="", IM_ValAcq="2,500.25", IM_CptImmo="245")

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(rapport["totaux_source_fcfa"]["valeur_origine_brute"], "1252500.75")

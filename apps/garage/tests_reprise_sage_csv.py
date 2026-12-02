"""Tests hors base de l'audit des exports Sage 100 Immobilisations."""
import csv
import tempfile
import unittest
from pathlib import Path

from apps.garage.reprise_sage_csv import (
    FICHIERS_REQUIS,
    _repartir_amortissements_cumules,
    auditer_dossier,
)


class PrevisualisationRepriseSageTests(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.dossier = Path(self.temporaire.name)
        self.tables = {nom: [] for nom in FICHIERS_REQUIS}
        self._ecrire_tous()

    def tearDown(self):
        self.temporaire.cleanup()

    def _ecrire_tous(self, separateur=";"):
        champs_cession_optionnels = (
            "CE_Regle", "CE_Taux", "CE_Commentaire", "CE_AmoResidu", "CE_AmoEcolFRS",
        )
        for nom, colonnes in FICHIERS_REQUIS.items():
            fieldnames = list(colonnes)
            if nom == "27_cessions.csv":
                fieldnames.extend(champs_cession_optionnels)
            with (self.dossier / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=fieldnames, delimiter=separateur)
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
            "26_dotations.csv", IM_Code="BUS-001", DO_TypeAmo="0", DO_DebutExo="2024-01-01",
            DO_FinExo="2024-12-31", DO_Etat="1", DO_EtatOrig="1", DO_MajCpta="1",
            DO_ValDeb="12500000", DO_Dotation="2500000", CE_No="0",
            DO_DateDeb="2024-01-01", DO_DateFin="2024-12-31",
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
            "26_dotations.csv", IM_Code="BUS-001", DO_TypeAmo="0", DO_DebutExo="2024-01-01",
            DO_FinExo="2024-12-31", DO_Etat="20", DO_EtatOrig="1", DO_MajCpta="0",
            DO_ValDeb="100", DO_Dotation="2500000", CE_No="0",
            DO_DateDeb="2024-01-01", DO_DateFin="2024-12-31",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertEqual(rapport["dotations"]["simulations_detectees"], 1)
        self.assertTrue(any("dotation(s) simulée(s)" in erreur for erreur in rapport["erreurs"]))



    def test_dotations_sont_ventilees_par_bien_plan_exercice_et_etat(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="12500000", IM_CptImmo="245",
        )
        commun = {
            "IM_Code": "BUS-001", "DO_TypeAmo": "0",
            "DO_DebutExo": "2024-01-01", "DO_FinExo": "2024-12-31",
            "DO_EtatOrig": "7", "DO_ValDeb": "12500000", "CE_No": "0",
            "DO_DateDeb": "2024-01-01", "DO_DateFin": "2024-12-31",
        }
        self._ligne("26_dotations.csv", **{
            **commun, "DO_Etat": "7", "DO_MajCpta": "1", "DO_Dotation": "2500000",
        })
        self._ligne("26_dotations.csv", **{
            **commun, "DO_Etat": "6", "DO_MajCpta": "0", "DO_Dotation": "300000",
        })

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        details = rapport["dotations"]["par_bien_plan_exercice_et_etat"]
        self.assertEqual(len(details), 2)
        cloture = next(item for item in details if item["etat"] == 7)
        calcule = next(item for item in details if item["etat"] == 6)
        self.assertEqual(cloture["immobilisation"], "BUS-001")
        self.assertEqual(cloture["libelle_plan"], "ECONOMIQUE")
        self.assertEqual(cloture["dotation_fcfa"], "2500000")
        self.assertTrue(cloture["mise_en_comptabilite"])
        self.assertEqual(calcule["dotation_fcfa"], "300000")
        self.assertFalse(calcule["mise_en_comptabilite"])
        self.assertEqual(rapport["dotations"]["lignes_maj_cpta_oui"], 1)
        self.assertEqual(rapport["dotations"]["lignes_maj_cpta_non"], 1)
        self.assertEqual(
            rapport["totaux_source_fcfa"]["dotations_tous_plans_brutes_non_comparables"],
            "2800000",
        )

    def test_domaines_reels_des_dotations_sont_controles(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "26_dotations.csv", IM_Code="BUS-001", DO_TypeAmo="5",
            DO_DebutExo="2024-01-01", DO_FinExo="2024-12-31",
            DO_Etat="12", DO_EtatOrig="1", DO_MajCpta="2", DO_ValDeb="100",
            DO_Dotation="10", CE_No="0", DO_DateDeb="2024-01-01", DO_DateFin="2024-12-31",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        texte = "\n".join(rapport["erreurs"])
        self.assertIn("DO_TypeAmo", texte)
        self.assertIn("DO_Etat", texte)
        self.assertIn("DO_MajCpta", texte)

    def test_historique_conserve_vnc_et_derniere_modification_par_norme(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="12500000", IM_CptImmo="245",
        )
        commun = {
            "IM_Code": "BUS-001", "IH_Type": "3", "IH_IFRS": "0",
            "IH_ValPrec": "12500000", "IH_ValNouv": "10000000",
            "IH_VNC01": "8000000", "IH_VNC02": "9000000",
            "IH_ImmoAnc": "245", "IH_AmoAnc": "2845", "IH_MajCpta": "1",
        }
        self._ligne("28_historiques.csv", **{
            **commun, "IH_Date": "2024-01-01", "IH_DateDeb": "2024-01-01", "IH_No": "1",
        })
        self._ligne("28_historiques.csv", **{
            **commun, "IH_Date": "2025-01-01", "IH_DateDeb": "2025-01-01",
            "IH_No": "2", "IH_ValNouv": "9000000", "IH_VNC01": "7000000",
        })

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        historique = rapport["historiques"]["par_bien_type_et_norme"]
        self.assertEqual(len(historique), 1)
        self.assertEqual(historique[0]["norme"], "NATIONALE")
        self.assertEqual(historique[0]["nombre_evenements"], 2)
        self.assertEqual(historique[0]["dernier_evenement"]["numero"], 2)
        self.assertEqual(historique[0]["dernier_evenement"]["vnc_economique_fcfa"], "7000000")

    def test_cession_preserve_etat_de_comptabilisation_et_vnc(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="12500000", IM_CptImmo="245",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-001", CE_Date="2025-06-30", CE_Quantite="2.5", CE_No="17",
            CE_NatCess="2", CE_ValCess="8000000", CE_Regle="1", CE_Taux="18.0",
            CE_Commentaire="Cession autocar", CE_Vnc="7000000", CE_AmoEco="5500000",
            CE_AmoResidu="125000", CE_AmoEcolFRS="5400000",
            CE_ValueCT="500000", CE_ValueLT="0", CE_TVA="1440000", CE_TVAReversee="0",
            CE_Regime="1", CE_Reprise="0", CE_Cloture="1", CE_MajCpta="1",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        cession = rapport["cessions"]["par_bien"][0]
        self.assertEqual(cession["immobilisation"], "BUS-001")
        self.assertEqual(cession["nombre_comptabilisees"], 1)
        self.assertEqual(cession["quantite_cedee"], "2.5")
        evenement = cession["evenements"][0]
        self.assertEqual(evenement["quantite_cedee"], "2.5")
        self.assertEqual(evenement["vnc_fcfa"], "7000000")
        self.assertEqual(evenement["nature_cession_code"], 2)
        self.assertEqual(evenement["regle_tva_code"], 1)
        self.assertEqual(evenement["taux_tva"], "18.0")
        self.assertEqual(evenement["commentaire"], "Cession autocar")
        self.assertEqual(evenement["montant_cession_fcfa"], "8000000")
        self.assertEqual(evenement["amortissements_residuels_fcfa"], "125000")
        self.assertEqual(evenement["amortissements_economiques_ifrs_fcfa"], "5400000")
        self.assertEqual(evenement["plus_value_court_terme_fcfa"], "500000")
        self.assertEqual(evenement["regime_plus_values"], True)
        synthese = rapport["cessions"]["synthese"]
        self.assertTrue(synthese["non_comparable_au_solde_gl"])
        self.assertEqual(synthese["nombre"], 1)
        self.assertEqual(synthese["par_mise_en_comptabilite"][0]["montant_cession_fcfa"], "8000000")
        self.assertTrue(synthese["quantite_cedee_non_totalisee"])
        self.assertNotIn("quantite_cedee", synthese["par_mise_en_comptabilite"][0])
        self.assertNotIn("quantite_cedee", synthese["par_nature"][0])
        self.assertEqual(synthese["par_mise_en_comptabilite"][0]["amortissements_residuels_fcfa"], "125000")
        nature = synthese["par_nature"][0]
        self.assertEqual(nature["amortissements_economiques_ifrs_fcfa"], "5400000")

    def test_synthese_cessions_separe_montants_natures_et_statut_comptable(self):
        for code in ("BUS-001", "BUS-002"):
            self._ligne(
                "18_immobilisations.csv", IM_Code=code, IM_Intitule="Autocar",
                FA_CodeFamille="", LI_No="", IM_ValAcq="12500000", IM_CptImmo="245",
            )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-001", CE_Date="2025-06-30", CE_Quantite="1", CE_No="17",
            CE_NatCess="2", CE_ValCess="8000000", CE_Vnc="7000000", CE_AmoEco="5500000",
            CE_ValueCT="500000", CE_ValueLT="0", CE_TVA="1440000", CE_TVAReversee="0",
            CE_Regime="1", CE_Reprise="0", CE_Cloture="1", CE_MajCpta="1",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-002", CE_Date="2025-07-15", CE_Quantite="0.5", CE_No="18",
            CE_NatCess="3", CE_ValCess="2000000", CE_Vnc="1500000", CE_AmoEco="500000",
            CE_ValueCT="0", CE_ValueLT="0", CE_TVA="0", CE_TVAReversee="0",
            CE_Regime="0", CE_Reprise="1", CE_Cloture="0", CE_MajCpta="0",
        )

        rapport = auditer_dossier(self.dossier)
        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        synthese = rapport["cessions"]["synthese"]
        self.assertEqual(synthese["nombre"], 2)
        etats = {ligne["mise_en_comptabilite"]: ligne for ligne in synthese["par_mise_en_comptabilite"]}
        self.assertEqual(etats[True]["montant_cession_fcfa"], "8000000")
        self.assertEqual(etats[False]["montant_cession_fcfa"], "2000000")
        self.assertEqual(etats[True]["vnc_fcfa"], "7000000")
        self.assertEqual(etats[False]["amortissements_economiques_fcfa"], "500000")
        natures = {ligne["nature_cession_code"]: ligne for ligne in synthese["par_nature"]}
        self.assertEqual(natures[2]["nombre"], 1)
        self.assertEqual(natures[3]["montant_cession_fcfa"], "2000000")
        quantites_par_bien = {
            ligne["immobilisation"]: ligne["quantite_cedee"]
            for ligne in rapport["cessions"]["par_bien"]
        }
        self.assertEqual(quantites_par_bien, {"BUS-001": "1", "BUS-002": "0.5"})
        self.assertTrue(synthese["quantite_cedee_non_totalisee"])
        self.assertTrue(all("quantite_cedee" not in ligne for ligne in synthese["par_mise_en_comptabilite"]))
        self.assertTrue(all("quantite_cedee" not in ligne for ligne in synthese["par_nature"]))

    def test_quantite_cession_non_numerique_est_refusee(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-001", CE_Date="2025-06-30",
            CE_Quantite="deux", CE_No="17", CE_NatCess="2",
            CE_ValCess="100", CE_Vnc="50", CE_AmoEco="25",
            CE_ValueCT="25", CE_ValueLT="0", CE_TVA="0", CE_TVAReversee="0",
            CE_Regime="0", CE_Reprise="0", CE_Cloture="1", CE_MajCpta="1",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("CE_Quantite" in erreur for erreur in rapport["erreurs"]))
        self.assertEqual(rapport["cessions"]["synthese"]["nombre"], 0)

    def test_nature_cession_hors_domaine_est_refusee(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-001", CE_Date="2025-06-30", CE_No="17",
            CE_NatCess="10", CE_ValCess="100", CE_Vnc="50", CE_AmoEco="50",
            CE_Cloture="1", CE_MajCpta="1",
        )
        rapport = auditer_dossier(self.dossier)
        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("CE_NatCess" in erreur and "hors domaine" in erreur for erreur in rapport["erreurs"]))

    def test_regle_tva_hors_domaine_est_refusee(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-001", CE_Date="2025-06-30", CE_Quantite="1",
            CE_No="17", CE_NatCess="2", CE_ValCess="100", CE_Regle="2",
            CE_Taux="18", CE_Commentaire="Règle invalide", CE_Vnc="50", CE_AmoEco="25",
            CE_AmoResidu="0", CE_AmoEcolFRS="25", CE_ValueCT="25", CE_ValueLT="0",
            CE_TVA="18", CE_TVAReversee="0", CE_Regime="0", CE_Reprise="0",
            CE_Cloture="1", CE_MajCpta="1",
        )
        rapport = auditer_dossier(self.dossier)
        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("CE_Regle" in erreur and "hors domaine" in erreur for erreur in rapport["erreurs"]))
        self.assertEqual(rapport["cessions"]["synthese"]["nombre"], 0)

    def test_csv_cession_sans_champs_facultatifs_reste_compatible(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-001", CE_Date="2025-06-30", CE_Quantite="1",
            CE_No="17", CE_NatCess="2", CE_ValCess="100", CE_Vnc="50", CE_AmoEco="25",
            CE_ValueCT="25", CE_ValueLT="0", CE_TVA="18", CE_TVAReversee="0",
            CE_Regime="0", CE_Reprise="0", CE_Cloture="1", CE_MajCpta="1",
        )
        chemin = self.dossier / "27_cessions.csv"
        with chemin.open("r", encoding="utf-8-sig", newline="") as flux:
            lecteur = csv.DictReader(flux, delimiter=";")
            lignes = list(lecteur)
        colonnes_anciennes = list(FICHIERS_REQUIS["27_cessions.csv"])
        with chemin.open("w", encoding="utf-8-sig", newline="") as flux:
            ecrivain = csv.DictWriter(flux, fieldnames=colonnes_anciennes, delimiter=";")
            ecrivain.writeheader()
            ecrivain.writerows({k: v for k, v in ligne.items() if k in colonnes_anciennes} for ligne in lignes)

        rapport = auditer_dossier(self.dossier)
        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        evenement = rapport["cessions"]["par_bien"][0]["evenements"][0]
        self.assertIsNone(evenement["regle_tva_code"])
        self.assertEqual(evenement["taux_tva"], "0")
        self.assertEqual(evenement["commentaire"], "")
        self.assertEqual(evenement["amortissements_residuels_fcfa"], "0")
        self.assertEqual(evenement["amortissements_economiques_ifrs_fcfa"], "0")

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

    def test_dotations_conservent_les_periodes_distinctes_de_l_index_sage(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="12500000", IM_CptImmo="245",
        )
        commun = {
            "IM_Code": "BUS-001", "DO_TypeAmo": "0",
            "DO_DebutExo": "2024-01-01", "DO_FinExo": "2024-12-31",
            "DO_Etat": "7", "DO_EtatOrig": "7", "DO_MajCpta": "1",
            "DO_ValDeb": "12500000", "DO_Dotation": "1250000", "CE_No": "0",
        }
        self._ligne("26_dotations.csv", **{
            **commun, "DO_DateDeb": "2024-01-01", "DO_DateFin": "2024-06-30",
        })
        self._ligne("26_dotations.csv", **{
            **commun, "DO_DateDeb": "2024-07-01", "DO_DateFin": "2024-12-31",
        })

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        details = rapport["dotations"]["par_bien_plan_exercice_et_etat"]
        self.assertEqual(len(details), 2)
        self.assertEqual(
            [(ligne["date_debut_dotation"], ligne["date_fin_dotation"]) for ligne in details],
            [("2024-01-01", "2024-06-30"), ("2024-07-01", "2024-12-31")],
        )

    def test_dotation_cession_est_rattachee_par_numero_a_la_meme_immobilisation(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar",
            FA_CodeFamille="", LI_No="", IM_ValAcq="12500000", IM_CptImmo="245",
        )
        self._ligne(
            "26_dotations.csv", IM_Code="BUS-001", DO_TypeAmo="0",
            DO_DebutExo="2024-01-01", DO_FinExo="2024-12-31",
            DO_Etat="2", DO_EtatOrig="2", DO_MajCpta="1",
            DO_ValDeb="12500000", DO_Dotation="0", CE_No="17",
            DO_DateDeb="2024-06-30", DO_DateFin="2024-06-30",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-001", CE_Date="2024-06-30", CE_No="17",
            CE_NatCess="2", CE_ValCess="8000000", CE_Vnc="7000000", CE_AmoEco="5500000", CE_ValueCT="500000", CE_ValueLT="0", CE_TVA="1440000", CE_TVAReversee="0", CE_Regime="1", CE_Reprise="0", CE_Cloture="1", CE_MajCpta="1",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        detail = rapport["dotations"]["par_bien_plan_exercice_et_etat"][0]
        self.assertEqual(detail["numero_cession"], 17)
        self.assertEqual(detail["numeros_cessions_rattachees"], [17])

    def test_dotation_cession_orpheline_ou_rattachee_a_un_autre_bien_est_refusee(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar A",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-002", IM_Intitule="Autocar B",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "26_dotations.csv", IM_Code="BUS-001", DO_TypeAmo="0",
            DO_DebutExo="2024-01-01", DO_FinExo="2024-12-31",
            DO_Etat="2", DO_EtatOrig="2", DO_MajCpta="1",
            DO_ValDeb="100", DO_Dotation="0", CE_No="17",
            DO_DateDeb="2024-06-30", DO_DateFin="2024-06-30",
        )
        self._ligne(
            "27_cessions.csv", IM_Code="BUS-002", CE_Date="2024-06-30", CE_No="17",
            CE_NatCess="3", CE_ValCess="100", CE_Vnc="50", CE_AmoEco="50", CE_ValueCT="0", CE_ValueLT="0", CE_TVA="0", CE_TVAReversee="0", CE_Regime="0", CE_Reprise="0", CE_Cloture="1", CE_MajCpta="1",
        )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("CE_No 17 appartient à BUS-002, pas à BUS-001" in e for e in rapport["erreurs"]))

    def test_numero_cession_sage_duplique_est_refuse(self):
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-001", IM_Intitule="Autocar A",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        self._ligne(
            "18_immobilisations.csv", IM_Code="BUS-002", IM_Intitule="Autocar B",
            FA_CodeFamille="", LI_No="", IM_ValAcq="100", IM_CptImmo="245",
        )
        for code, date in (("BUS-001", "2024-06-30"), ("BUS-002", "2024-07-01")):
            self._ligne(
                "27_cessions.csv", IM_Code=code, CE_Date=date, CE_No="17",
                CE_NatCess="3", CE_ValCess="100", CE_Vnc="50", CE_AmoEco="50", CE_ValueCT="0", CE_ValueLT="0", CE_TVA="0", CE_TVAReversee="0", CE_Regime="0", CE_Reprise="0", CE_Cloture="1", CE_MajCpta="1",
            )

        rapport = auditer_dossier(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("CE_No dupliqué 17" in e for e in rapport["erreurs"]))



class RepartitionAmortissementsCumulesSageTests(unittest.TestCase):
    def test_cumuls_economiques_et_derogatoires_sont_groupes_par_compte(self):
        resultat = _repartir_amortissements_cumules([
            {
                "IM_Code": "BUS-001",
                "IM_Compte01": "2845000",
                "IM_CumulMajCptaEco": "1 000 000",
                "IM_Compte03": "2845000",
                "IM_CumulMajCptaDerog": "200000",
            },
            {
                "IM_Code": "BUS-002",
                "IM_Compte01": "2845000",
                "IM_CumulMajCptaEco": "3 000 000",
                "IM_Compte03": "",
                "IM_CumulMajCptaDerog": "0",
            },
        ])

        compte = resultat["par_compte"]["2845000"]
        self.assertEqual(compte["immobilisations"], 2)
        self.assertEqual(compte["cumul_comptabilise_fcfa"], "4200000")
        self.assertEqual(compte["par_nature"]["ECONOMIQUE"], {
            "immobilisations": 2,
            "cumul_comptabilise_fcfa": "4000000",
        })
        self.assertEqual(compte["par_nature"]["DEROGATOIRE"], {
            "immobilisations": 1,
            "cumul_comptabilise_fcfa": "200000",
        })
        self.assertEqual(resultat["erreurs"], [])

    def test_cumul_non_nul_sans_compte_est_signale(self):
        resultat = _repartir_amortissements_cumules([{
            "IM_Code": "BUS-003",
            "IM_Compte01": "",
            "IM_CumulMajCptaEco": "150000",
            "IM_Compte03": "",
            "IM_CumulMajCptaDerog": "0",
        }])

        self.assertEqual(resultat["sans_compte"], 1)
        self.assertEqual(resultat["par_compte"], {})
        self.assertIn("sans IM_Compte01", resultat["erreurs"][0][1])

    def test_cumul_negatif_et_compte_hors_classe_28_sont_signales(self):
        resultat = _repartir_amortissements_cumules([
            {
                "IM_Code": "BUS-004",
                "IM_Compte01": "2845000",
                "IM_CumulMajCptaEco": "-10",
                "IM_Compte03": "",
                "IM_CumulMajCptaDerog": "0",
            },
            {
                "IM_Code": "BUS-005",
                "IM_Compte01": "6811000",
                "IM_CumulMajCptaEco": "100",
                "IM_Compte03": "",
                "IM_CumulMajCptaDerog": "0",
            },
        ])

        self.assertEqual(len(resultat["erreurs"]), 2)
        self.assertIn("négatif", resultat["erreurs"][0][1])
        self.assertIn("classe 28", resultat["erreurs"][1][1])

"""Tests du pré-contrôle en lecture seule des exports Sage 100 Comptabilité."""
import csv
import json
import re
import tempfile
import unittest
from io import StringIO
from pathlib import Path

from django.core.management import call_command

from apps.garage.reprise_sage_mae import (
    FICHIERS_MAE_REQUIS,
    auditer_dossier_mae,
    generer_modele_mapping_comptes,
)


class PrevisualisationRepriseSageComptabiliteTests(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.dossier = Path(self.temporaire.name)
        self.tables = {nom: [] for nom in FICHIERS_MAE_REQUIS}
        self.tables["02_comptes_generaux.csv"] = [
            {"CG_Num": "2450000", "CG_Type": "0", "CG_Intitule": "Matériel de transport", "N_Nature": "11"},
            {"CG_Num": "2845000", "CG_Type": "0", "CG_Intitule": "Amortissement matériel", "N_Nature": "6"},
        ]
        self.tables["03_journaux.csv"] = [
            {"JO_Num": "OD", "JO_Intitule": "Opérations diverses", "JO_Type": "3"},
            {"JO_Num": "AN", "JO_Intitule": "À nouveaux", "JO_Type": "4"},
        ]
        self.tables["04_sections_analytiques.csv"] = [
            {"N_Analytique": "1", "CA_Num": "VEHICULE", "CA_Intitule": "Matériel roulant", "CA_Type": "0"},
        ]
        self.tables["05_repartitions_analytiques.csv"] = [
            {"CG_Num": "2450000", "N_Analytique": "1", "CA_Num": "VEHICULE", "CG_ATRepart": "0", "CG_AVRepart": "100"},
        ]
        self.tables["06_mouvements_comptes_2_28.csv"] = [
            {
                "JO_Num": "OD", "EC_No": "1", "EC_NoLink": "0", "JM_Date": "2024-01-01",
                "EC_Jour": "15", "EC_Piece": "ACH-1", "CG_Num": "2450000",
                "EC_Sens": "0", "EC_Montant": "12500000", "EC_CType": "0", "EC_ANType": "0",
            },
            {
                "JO_Num": "OD", "EC_No": "2", "EC_NoLink": "0", "JM_Date": "2024-01-01",
                "EC_Jour": "15", "EC_Piece": "ACH-1", "CG_Num": "2845000",
                "EC_Sens": "1", "EC_Montant": "2500000", "EC_CType": "0", "EC_ANType": "0",
            },
            {
                "JO_Num": "AN", "EC_No": "3", "EC_NoLink": "1", "JM_Date": "2025-01-01",
                "EC_Jour": "1", "EC_Piece": "AN-2025", "CG_Num": "2450000",
                "EC_Sens": "0", "EC_Montant": "12500000", "EC_CType": "0", "EC_ANType": "1",
            },
            {
                "JO_Num": "AN", "EC_No": "4", "EC_NoLink": "2", "JM_Date": "2025-01-01",
                "EC_Jour": "1", "EC_Piece": "AN-2025", "CG_Num": "2845000",
                "EC_Sens": "1", "EC_Montant": "2500000", "EC_CType": "0", "EC_ANType": "1",
            },
        ]
        self.tables["07_soldes_comptes_2_28.csv"] = [
            {
                "CG_Num": "2450000", "EC_CType": "0", "nombre_lignes": "2",
                "total_debit": "25000000", "total_credit": "0",
                "solde_debit_moins_credit": "25000000", "date_arret": "2025-12-31",
            },
            {
                "CG_Num": "2845000", "EC_CType": "0", "nombre_lignes": "2",
                "total_debit": "0", "total_credit": "5000000",
                "solde_debit_moins_credit": "-5000000", "date_arret": "2025-12-31",
            },
        ]
        self.tables["08_mouvements_journaux.csv"] = [
            {"JO_Num": "OD", "JM_Date": "2024-01-01", "JM_Cloture": "0", "JM_Impression": "0"},
            {"JO_Num": "AN", "JM_Date": "2025-01-01", "JM_Cloture": "2", "JM_Impression": "2"},
        ]
        self.tables["09_mouvements_analytiques.csv"] = [
            {
                "EC_No": "1", "CG_Num": "2450000", "JO_Num": "OD", "JM_Date": "2024-01-01",
                "EC_Sens": "0", "EC_Montant": "12500000", "EC_CType": "0", "EC_ANType": "0",
                "N_Analytique": "1", "EA_Ligne": "1", "CA_Num": "VEHICULE",
                "EA_Montant": "12500000", "EA_Quantite": "1",
            },
            {
                "EC_No": "3", "CG_Num": "2450000", "JO_Num": "AN", "JM_Date": "2025-01-01",
                "EC_Sens": "0", "EC_Montant": "12500000", "EC_CType": "0", "EC_ANType": "1",
                "N_Analytique": "1", "EA_Ligne": "1", "CA_Num": "VEHICULE",
                "EA_Montant": "12500000", "EA_Quantite": "1",
            },
        ]
        self._ecrire_tous()

    def tearDown(self):
        self.temporaire.cleanup()

    def _ecrire_tous(self, separateur=";"):
        for nom, colonnes in FICHIERS_MAE_REQUIS.items():
            with (self.dossier / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=list(colonnes), delimiter=separateur)
                ecrivain.writeheader()
                ecrivain.writerows(self.tables[nom])

    def test_source_mae_valide_recalcule_et_verifie_les_soldes_2_28(self):
        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertFalse(rapport["import_erp_autorise"])
        self.assertEqual(rapport["periodes_journaux"]["nombre"], 2)
        self.assertEqual(rapport["soldes"]["date_arret"], "2025-12-31")
        soldes = {ligne["compte"]: ligne for ligne in rapport["soldes"]["par_compte"]}
        self.assertEqual(soldes["2450000"]["solde_debit_moins_credit"], "25000000")
        self.assertEqual(soldes["2845000"]["solde_debit_moins_credit"], "-5000000")

    def test_mouvement_doit_referencer_un_couple_journal_periode_existant(self):
        self.tables["06_mouvements_comptes_2_28.csv"][0]["JM_Date"] = "2024-02-01"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("couple journal/période absent de F_JMOUV" in erreur for erreur in rapport["erreurs"]))

    def test_periodes_journal_dupliquees_et_etats_hors_domaine_sont_refuses(self):
        self.tables["08_mouvements_journaux.csv"].append(
            self.tables["08_mouvements_journaux.csv"][0].copy()
        )
        self.tables["08_mouvements_journaux.csv"].append({
            "JO_Num": "ZZ", "JM_Date": "2026-01-01", "JM_Cloture": "3", "JM_Impression": "3",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        texte = "\n".join(rapport["erreurs"])
        self.assertIn("couple JO_Num/JM_Date dupliqué", texte)
        self.assertIn("journal inconnu", texte)
        self.assertIn("JM_Cloture hors domaine", texte)
        self.assertIn("JM_Impression hors domaine", texte)

    def test_ec_nolink_et_types_de_report_a_nouveau_sont_conserves(self):
        rapport = auditer_dossier_mae(self.dossier)

        self.assertEqual(rapport["mouvements"]["avec_lien_historique"], 2)
        self.assertEqual(rapport["mouvements"]["par_type_an"], {"0": 2, "1": 2})
        self.assertEqual(rapport["mouvements"]["exemples_liens"][0]["ec_no_link"], "1")


    def test_imputations_analytiques_sont_rattachees_aux_ecritures_et_plans(self):
        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        analytique = rapport["mouvements_analytiques"]
        self.assertEqual(analytique["nombre"], 2)
        self.assertEqual(analytique["ecritures_avec_analytique"], 2)
        self.assertEqual(analytique["ecritures_sans_analytique"], 2)
        self.assertEqual(analytique["par_plan"], [{
            "plan": 1,
            "nombre_lignes": 2,
            "sections": ["VEHICULE"],
            "total_montant": "25000000",
            "total_quantite": "2",
        }])

    def test_fichier_analytique_ne_peut_pas_melanger_les_classes_comptables(self):
        mouvement_classe_2 = self.tables["09_mouvements_analytiques.csv"][0].copy()
        self.tables["12_mouvements_analytiques_68_69_79.csv"].append(mouvement_classe_2)
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any(
            "12_mouvements_analytiques_68_69_79.csv" in erreur
            and "hors périmètre comptable attendu" in erreur
            for erreur in rapport["erreurs"]
        ))
    def test_imputation_analytique_orpheline_est_refusee(self):
        self.tables["09_mouvements_analytiques.csv"][0]["EC_No"] = "999"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any(
            "09_mouvements_analytiques.csv" in erreur
            and "EC_No absent des mouvements du périmètre classe 2 (999)" in erreur
            for erreur in rapport["erreurs"]
        ))

    def test_imputation_analytique_exige_section_imputable_et_cle_unique(self):
        self.tables["09_mouvements_analytiques.csv"][0]["CA_Num"] = "INCONNUE"
        self.tables["09_mouvements_analytiques.csv"].append(
            self.tables["09_mouvements_analytiques.csv"][0].copy()
        )
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        texte = "\n".join(rapport["erreurs"])
        self.assertIn("section inconnue 1/INCONNUE", texte)
        self.assertIn("clé EC_No/N_Analytique/EA_Ligne dupliquée", texte)

    def test_imputation_analytique_conserve_la_coherence_de_l_ecriture_source(self):
        self.tables["09_mouvements_analytiques.csv"][0]["CG_Num"] = "2845000"
        self.tables["09_mouvements_analytiques.csv"][0]["EC_Montant"] = "12500001"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        texte = "\n".join(rapport["erreurs"])
        self.assertIn("CG_Num ne correspond pas à EC_No 1", texte)
        self.assertIn("EC_Montant ne correspond pas à EC_No 1", texte)

    def test_total_exporte_incoherent_est_refuse(self):
        self.tables["07_soldes_comptes_2_28.csv"][0]["total_debit"] = "24999999"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("total incohérent" in erreur for erreur in rapport["erreurs"]))

    def test_compte_et_journal_inconnus_sont_signales(self):
        self.tables["06_mouvements_comptes_2_28.csv"][0]["CG_Num"] = "2999999"
        self.tables["06_mouvements_comptes_2_28.csv"][0]["JO_Num"] = "ZZ"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        texte = "\n".join(rapport["erreurs"])
        self.assertIn("compte inconnu", texte)
        self.assertIn("journal inconnu", texte)

    def test_repartition_equilibre_exige_une_valeur_nulle(self):
        self.tables["05_repartitions_analytiques.csv"][0]["CG_ATRepart"] = "1"
        self.tables["05_repartitions_analytiques.csv"][0]["CG_AVRepart"] = "100"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("équilibre exige CG_AVRepart=0" in erreur for erreur in rapport["erreurs"]))

    def test_rapprochement_imo_signale_comptes_absents_et_sections_ambigues(self):
        self.tables["04_sections_analytiques.csv"].append({
            "N_Analytique": "2", "CA_Num": "VEHICULE",
            "CA_Intitule": "Matériel roulant bis", "CA_Type": "0",
        })
        self._ecrire_tous()
        rapport_imo = {
            "controle_source_ok": True,
            "empreinte_export": "a" * 64,
            "comptes_sources": ["2450000", "2999999"],
            "sections_analytiques_sources": ["VEHICULE", "INCONNUE"],
            "sections_analytiques_par_plan": [
                {"N_Analytique": "1", "CA_Num": "VEHICULE"},
                {"N_Analytique": "3", "CA_Num": "INCONNUE"},
            ],
            "valeur_origine_par_compte_immo": {
                "2450000": {"immobilisations": 1, "valeur_origine_fcfa": "12500000"},
            },
        }

        rapport = auditer_dossier_mae(self.dossier, rapport_immobilisations=rapport_imo)

        self.assertFalse(rapport["controle_source_ok"])
        rapprochement = rapport["rapprochement_immobilisations"]
        self.assertEqual(rapprochement["comptes_absents_mae"], ["2999999"])
        self.assertEqual(rapprochement["sections_absentes_mae"], ["3/INCONNUE"])
        self.assertEqual(rapprochement["sections_ambigues"], [])
        self.assertEqual(rapprochement["empreinte_imo"], "a" * 64)
        self.assertEqual(
            rapprochement["valeurs_brutes_vs_soldes_nets"][0]["ecart_indicatif_non_conclusif"],
            "12500000",
        )

    def test_compte_famille_a_confirmer_est_rapproche_separement_du_grand_livre(self):
        rapport_imo = {
            "controle_source_ok": True,
            "empreinte_export": "a" * 64,
            "comptes_sources": ["2450000"],
            "sections_analytiques_sources": [],
            "sections_analytiques_par_plan": [],
            "valeur_origine_par_compte_immo": {},
            "valeur_origine_par_compte_famille_a_confirmer": {
                "2450000": {"immobilisations": 1, "valeur_origine_fcfa": "12500000"},
            },
        }

        rapport = auditer_dossier_mae(self.dossier, rapport_immobilisations=rapport_imo)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        candidats = rapport["rapprochement_immobilisations"]["valeurs_famille_a_confirmer_vs_soldes_nets"]
        self.assertEqual(len(candidats), 1)
        self.assertEqual(candidats[0]["compte"], "2450000")
        self.assertIn("FA_AEImmo", candidats[0]["source_compte"])
        self.assertEqual(candidats[0]["valeur_origine_imo_a_confirmer"], "12500000")
        self.assertEqual(len(candidats[0]["soldes_mae_par_type"]), 1)

    def test_ancien_rapport_imo_signale_une_section_ambigue_entre_plans(self):
        self.tables["04_sections_analytiques.csv"].append({
            "N_Analytique": "2", "CA_Num": "VEHICULE",
            "CA_Intitule": "Matériel roulant bis", "CA_Type": "0",
        })
        self._ecrire_tous()
        rapport_imo = {
            "controle_source_ok": True,
            "empreinte_export": "a" * 64,
            "comptes_sources": [],
            "sections_analytiques_sources": ["VEHICULE"],
            "valeur_origine_par_compte_immo": {},
        }

        rapport = auditer_dossier_mae(self.dossier, rapport_immobilisations=rapport_imo)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(
            rapport["rapprochement_immobilisations"]["sections_ambigues"],
            [{"code": "VEHICULE", "plans": [1, 2]}],
        )

    def test_mapping_ne_devine_jamais_le_compte_erp_cible(self):
        rapport = auditer_dossier_mae(self.dossier)
        lignes = generer_modele_mapping_comptes(rapport)

        self.assertEqual([ligne["compte_source_sage"] for ligne in lignes], ["2450000", "2845000"])
        self.assertTrue(all(ligne["compte_erp_cible"] == "" for ligne in lignes))
        self.assertTrue(all(ligne["validation"] == "A_VALIDER" for ligne in lignes))

    def test_modele_mapping_inclut_soldes_28_29_absents_de_imo(self):
        rapport = auditer_dossier_mae(self.dossier)
        rapport["rapprochement_immobilisations"] = {
            "effectue": True,
            "comptes_sources": ["2450000"],
        }
        rapport["comptes"]["par_code"].update({
            "2810000": {"type": 0, "intitule": "Amortissements du matériel"},
            "2910000": {"type": 0, "intitule": "Dépréciations du matériel"},
        })
        rapport["soldes"]["par_compte"].extend([
            {
                "compte": "2810000", "ec_ctype": 0, "nombre_lignes": 1,
                "total_debit": "0", "total_credit": "250000",
                "solde_debit_moins_credit": "-250000",
            },
            {
                "compte": "2910000", "ec_ctype": 0, "nombre_lignes": 1,
                "total_debit": "0", "total_credit": "50000",
                "solde_debit_moins_credit": "-50000",
            },
        ])

        lignes = generer_modele_mapping_comptes(rapport)

        self.assertEqual(
            [ligne["compte_source_sage"] for ligne in lignes],
            ["2450000", "2810000", "2845000", "2910000"],
        )
        self.assertTrue(all(ligne["compte_erp_cible"] == "" for ligne in lignes))
        self.assertTrue(all(ligne["role_comptable_a_valider"] == "" for ligne in lignes))

    def test_mouvements_68_69_79_et_soldes_sont_controles_et_inclus_dans_mapping(self):
        comptes = [
            ("6811000", "Dotations aux amortissements", 0, "1250", "1250", "0", "1250"),
            ("6914000", "Dotations aux dépréciations", 0, "300", "300", "0", "300"),
            ("7914000", "Reprises de dépréciations", 1, "200", "0", "200", "-200"),
            ("7980000", "Reprises d'amortissements", 1, "100", "0", "100", "-100"),
            ("7990000", "Reprises de subventions", 1, "50", "0", "50", "-50"),
        ]
        for index, (code, intitule, sens, montant, debit, credit, net) in enumerate(comptes):
            self.tables["02_comptes_generaux.csv"].append({
                "CG_Num": code, "CG_Type": "0", "CG_Intitule": intitule, "N_Nature": "6",
            })
            self.tables["10_mouvements_comptes_68_69_79.csv"].append({
                "JO_Num": "OD", "EC_No": str(5 + index), "EC_NoLink": "0",
                "JM_Date": "2024-01-01", "EC_Jour": "15", "EC_Piece": "DOT-REPRISE",
                "CG_Num": code, "EC_Sens": str(sens), "EC_Montant": montant,
                "EC_CType": "0", "EC_ANType": "0",
            })
            self.tables["11_soldes_comptes_68_69_79.csv"].append({
                "CG_Num": code, "EC_CType": "0", "nombre_lignes": "1",
                "total_debit": debit, "total_credit": credit,
                "solde_debit_moins_credit": net, "date_arret": "2025-12-31",
            })
        self.tables["12_mouvements_analytiques_68_69_79.csv"].append({
            "EC_No": "5", "CG_Num": "6811000", "JO_Num": "OD", "JM_Date": "2024-01-01",
            "EC_Sens": "0", "EC_Montant": "1250", "EC_CType": "0", "EC_ANType": "0",
            "N_Analytique": "1", "EA_Ligne": "1", "CA_Num": "VEHICULE",
            "EA_Montant": "1250", "EA_Quantite": "1",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertFalse(rapport["import_erp_autorise"])
        mouvements = rapport["mouvements_comptes_resultat"]
        self.assertEqual(mouvements["nombre"], 5)
        self.assertEqual(mouvements["nombre_soldes"], 5)
        self.assertEqual(mouvements["date_arret"], "2025-12-31")
        soldes = {ligne["compte"]: ligne for ligne in mouvements["par_compte"]}
        self.assertEqual(soldes["7914000"]["solde_debit_moins_credit"], "-200")
        self.assertFalse(mouvements["equilibre_global_verifiable"])
        self.assertEqual(rapport["mouvements_analytiques"]["nombre"], 3)

        modele = generer_modele_mapping_comptes(rapport)
        codes = {ligne["compte_source_sage"] for ligne in modele}
        self.assertTrue({code for code, *_ in comptes}.issubset(codes))
        self.assertTrue(all(ligne["compte_erp_cible"] == "" for ligne in modele))

    def test_ec_no_resultat_duplique_avec_classe_2_est_refuse(self):
        self.tables["02_comptes_generaux.csv"].append({
            "CG_Num": "6811000", "CG_Type": "0", "CG_Intitule": "Dotations", "N_Nature": "6",
        })
        self.tables["10_mouvements_comptes_68_69_79.csv"].append({
            "JO_Num": "OD", "EC_No": "1", "EC_NoLink": "0", "JM_Date": "2024-01-01",
            "EC_Jour": "15", "EC_Piece": "DUP", "CG_Num": "6811000",
            "EC_Sens": "0", "EC_Montant": "10", "EC_CType": "0", "EC_ANType": "0",
        })
        self.tables["11_soldes_comptes_68_69_79.csv"].append({
            "CG_Num": "6811000", "EC_CType": "0", "nombre_lignes": "1",
            "total_debit": "10", "total_credit": "0",
            "solde_debit_moins_credit": "10", "date_arret": "2025-12-31",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("EC_No dupliqué entre les exports comptables" in erreur for erreur in rapport["erreurs"]))

    def test_total_export_68_69_79_incoherent_est_refuse(self):
        self.tables["02_comptes_generaux.csv"].append({
            "CG_Num": "6811000", "CG_Type": "0", "CG_Intitule": "Dotations", "N_Nature": "6",
        })
        self.tables["10_mouvements_comptes_68_69_79.csv"].append({
            "JO_Num": "OD", "EC_No": "5", "EC_NoLink": "0", "JM_Date": "2024-01-01",
            "EC_Jour": "15", "EC_Piece": "DOT", "CG_Num": "6811000",
            "EC_Sens": "0", "EC_Montant": "100", "EC_CType": "0", "EC_ANType": "0",
        })
        self.tables["11_soldes_comptes_68_69_79.csv"].append({
            "CG_Num": "6811000", "EC_CType": "0", "nombre_lignes": "1",
            "total_debit": "99", "total_credit": "0",
            "solde_debit_moins_credit": "99", "date_arret": "2025-12-31",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("11_soldes_comptes_68_69_79.csv : total incohérent" in erreur for erreur in rapport["erreurs"]))
    def test_code_compte_duplique_est_refuse(self):
        self.tables["02_comptes_generaux.csv"].append(self.tables["02_comptes_generaux.csv"][0].copy())
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("CG_Num dupliqués" in erreur for erreur in rapport["erreurs"]))

    def test_centralisation_reste_separee_dans_les_soldes(self):
        mouvement = self.tables["06_mouvements_comptes_2_28.csv"][0].copy()
        mouvement.update({"EC_No": "5", "EC_CType": "1", "EC_Montant": "750"})
        self.tables["06_mouvements_comptes_2_28.csv"].append(mouvement)
        self.tables["07_soldes_comptes_2_28.csv"].append({
            "CG_Num": "2450000", "EC_CType": "1", "nombre_lignes": "1",
            "total_debit": "750", "total_credit": "0",
            "solde_debit_moins_credit": "750", "date_arret": "2025-12-31",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(
            {(ligne["compte"], ligne["ec_ctype"]) for ligne in rapport["soldes"]["par_compte"]},
            {("2450000", 0), ("2450000", 1), ("2845000", 0)},
        )

    def test_ecriture_apres_date_arret_est_refusee(self):
        self.tables["06_mouvements_comptes_2_28.csv"][0]["JM_Date"] = "2026-01-01"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("dépasse la date d'arrêt" in erreur for erreur in rapport["erreurs"]))

    def test_commande_django_ecrit_le_rapport_et_le_mapping_sans_import(self):
        rapport_path = self.dossier / "rapport_mae.json"
        mapping_path = self.dossier / "mapping_comptes.csv"
        sortie = StringIO()

        call_command(
            "previsualiser_reprise_sage_comptabilite",
            str(self.dossier),
            rapport=str(rapport_path),
            mapping=str(mapping_path),
            stdout=sortie,
        )

        rapport = json.loads(rapport_path.read_text(encoding="utf-8"))
        with mapping_path.open("r", encoding="utf-8-sig", newline="") as flux:
            mapping = list(csv.DictReader(flux, delimiter=";"))
        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertFalse(rapport["import_erp_autorise"])
        self.assertEqual(len(mapping), 2)
        self.assertTrue(all(ligne["compte_erp_cible"] == "" for ligne in mapping))
        self.assertIn("Import ERP toujours interdit", sortie.getvalue())

    def test_compte_de_type_total_ne_peut_pas_recevoir_de_mouvement_ni_repartition(self):
        self.tables["02_comptes_generaux.csv"][0]["CG_Type"] = "1"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        texte = "\n".join(rapport["erreurs"])
        self.assertIn("type Total, non imputable", texte)

    def test_sens_debit_credit_hors_domaine_est_refuse(self):
        self.tables["06_mouvements_comptes_2_28.csv"][0]["EC_Sens"] = "2"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any("EC_Sens doit valoir 0" in erreur for erreur in rapport["erreurs"]))

    def test_date_arret_au_format_francais_est_lue(self):
        for ligne in self.tables["07_soldes_comptes_2_28.csv"]:
            ligne["date_arret"] = "31/12/2025"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(rapport["soldes"]["date_arret"], "2025-12-31")

    def test_script_sql_mae_est_strictement_en_lecture_seule(self):
        script = Path(__file__).with_name("export_sage100_comptabilite_lecture_seule.sql").read_text(encoding="utf-8")
        sans_commentaires = re.sub(r"/\*.*?\*/|--.*?$", "", script, flags=re.S | re.M)

        self.assertEqual(len(re.findall(r"\bSELECT\b", sans_commentaires, flags=re.I)), 12)
        self.assertIn("COL_LENGTH('dbo.F_ECRITUREC', 'EC_NoLink')", sans_commentaires)
        self.assertIn("COL_LENGTH('dbo.F_ECRITUREA', 'EA_Ligne')", sans_commentaires)
        self.assertIn("INNER JOIN dbo.F_ECRITUREC AS e ON e.EC_No = a.EC_No", sans_commentaires)
        self.assertIn("THROW 51000", sans_commentaires)
        self.assertNotRegex(
            sans_commentaires,
            r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE)\b",
        )
        for champ in ("EC_NoLink", "EC_ANType", "EC_CType", "solde_debit_moins_credit"):
            self.assertIn(champ, sans_commentaires)
        for prefixe in ("68%", "69%", "79%"):
            self.assertIn(f"e.CG_Num LIKE '{prefixe}'", sans_commentaires)
        self.assertIn("12_mouvements_analytiques_68_69_79.csv", script)

"""Tests du pré-contrôle en lecture seule des exports Sage 100 Comptabilité."""
import csv
import json
import re
import tempfile
import unittest
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from apps.comptabilite.models import Compte

from apps.garage.reprise_sage_mae import (
    FICHIERS_MAE_REQUIS,
    _decrire_types_an,
    auditer_dossier_mae,
    generer_modele_mapping_comptes,
    valider_mapping_comptes,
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

    def _ecrire_tous(self, separateur=";", schema_legacy=False):
        for nom, colonnes in FICHIERS_MAE_REQUIS.items():
            colonnes_export = list(colonnes)
            if nom in {
                "06_mouvements_comptes_2_28.csv",
                "10_mouvements_comptes_68_69_79.csv",
            }:
                par_numero = {
                    str(source.get("EC_No", "") or "").strip(): source
                    for source in self.tables[nom]
                    if str(source.get("EC_No", "") or "").strip()
                }
                if schema_legacy:
                    colonnes_export.append("EC_NoLinkOrigine")
                else:
                    colonnes_export.extend(("EC_NoLinkCible", "EC_ANTypeCible"))
                for ligne in self.tables[nom]:
                    lien = str(ligne.get("EC_NoLink", "") or "").strip()
                    cible = par_numero.get(lien)
                    if schema_legacy:
                        ligne.setdefault(
                            "EC_NoLinkOrigine",
                            str(cible.get("EC_No", "")) if cible else "",
                        )
                    else:
                        ligne.setdefault(
                            "EC_NoLinkCible",
                            str(cible.get("EC_No", "")) if cible else "",
                        )
                        ligne.setdefault(
                            "EC_ANTypeCible",
                            str(cible.get("EC_ANType", "")) if cible else "",
                        )
            with (self.dossier / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=colonnes_export, delimiter=separateur)
                ecrivain.writeheader()
                ecrivain.writerows({
                    colonne: ligne.get(colonne, "")
                    for colonne in colonnes_export
                } for ligne in self.tables[nom])

    def _mapping_rempli(self, avec_resultat=False):
        lignes = [
            {
                "compte_source_sage": "2450000",
                "compte_erp_cible": "2441000",
                "role_comptable_a_valider": "IMMOBILISATION",
                "validation": "VALIDE",
            },
            {
                "compte_source_sage": "2845000",
                "compte_erp_cible": "2841000",
                "role_comptable_a_valider": "AMORTISSEMENT",
                "validation": "VALIDE",
            },
        ]
        if avec_resultat:
            lignes.extend([
                {
                    "compte_source_sage": "6811000",
                    "compte_erp_cible": "6811000",
                    "role_comptable_a_valider": "DOTATION_AMORTISSEMENT",
                    "validation": "VALIDE",
                },
                {
                    "compte_source_sage": "6914000",
                    "compte_erp_cible": "6914000",
                    "role_comptable_a_valider": "DOTATION_PROVISION_EXPLOITATION",
                    "validation": "VALIDE",
                },
                {
                    "compte_source_sage": "7914000",
                    "compte_erp_cible": "7914000",
                    "role_comptable_a_valider": "REPRISE_DEPRECIATION",
                    "validation": "VALIDE",
                },
            ])
        return lignes

    def _comptes_erp(self):
        return [
            {"numero": "2441000", "intitule": "Matériel de transport", "actif": True},
            {"numero": "2841000", "intitule": "Amortissements matériel", "actif": True},
            {"numero": "6811000", "intitule": "Dotations aux amortissements", "actif": True},
            {"numero": "6914000", "intitule": "Dotations aux dépréciations", "actif": True},
            {"numero": "7914000", "intitule": "Reprises de dépréciations", "actif": True},
        ]

    def _ajouter_mouvements_resultat(self):
        lignes = [
            ("6811000", "Dotations aux amortissements", 0, "1250", "1250", "0", "6"),
            ("6914000", "Dotations aux dépréciations", 0, "300", "300", "0", "6"),
            ("7914000", "Reprises de dépréciations", 1, "200", "0", "200", "7"),
        ]
        for index, (code, intitule, sens, montant, debit, credit, nature) in enumerate(lignes, start=5):
            self.tables["02_comptes_generaux.csv"].append({
                "CG_Num": code, "CG_Type": "0", "CG_Intitule": intitule, "N_Nature": nature,
            })
            self.tables["10_mouvements_comptes_68_69_79.csv"].append({
                "JO_Num": "OD", "EC_No": str(index), "EC_NoLink": "0",
                "JM_Date": "2024-01-01", "EC_Jour": "15", "EC_Piece": "DOT-REPRISE",
                "CG_Num": code, "EC_Sens": str(sens), "EC_Montant": montant,
                "EC_CType": "0", "EC_ANType": "0",
            })
            self.tables["11_soldes_comptes_68_69_79.csv"].append({
                "CG_Num": code, "EC_CType": "0", "nombre_lignes": "1",
                "total_debit": debit, "total_credit": credit,
                "solde_debit_moins_credit": str(
                    Decimal(debit) - Decimal(credit)
                ),
                "date_arret": "2025-12-31",
            })
        self._ecrire_tous()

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
        self.assertEqual(rapport["mouvements"]["liens_historique_verifies"], 2)
        self.assertEqual(rapport["mouvements"]["par_type_an"], {"0": 2, "1": 2})
        self.assertEqual(rapport["mouvements"]["exemples_liens"][0]["ec_no"], "3")
        self.assertEqual(rapport["mouvements"]["exemples_liens"][0]["ec_no_link"], "1")
        self.assertEqual(rapport["mouvements"]["exemples_liens"][0]["ec_no_link_cible"], "1")
        self.assertEqual(rapport["mouvements"]["exemples_liens"][0]["ec_an_type_cible"], 0)
        self.assertEqual(rapport["mouvements"]["exemples_liens"][0]["orientation_lien"], "non_deduite")
        self.assertEqual(rapport["mouvements"]["types_a_nouveau"], [
            {"code": 0, "libelle": "Non", "nombre": 2},
            {"code": 1, "libelle": "Écriture reprise détail", "nombre": 2},
        ])

    def test_ec_nolink_resout_les_deux_orientations_sans_en_deduire_le_sens(self):
        mouvements = self.tables["06_mouvements_comptes_2_28.csv"]
        # La documentation Sage V12.25 décrit aussi le lien de l'écriture
        # source vers l'écriture d'à-nouveau générée.
        mouvements[0]["EC_NoLink"] = "3"
        mouvements[0]["EC_NoLinkCible"] = "3"
        mouvements[0]["EC_ANTypeCible"] = "1"
        mouvements[2]["EC_NoLink"] = "0"
        mouvements[2]["EC_NoLinkCible"] = ""
        mouvements[2]["EC_ANTypeCible"] = ""
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        lien = next(
            exemple for exemple in rapport["mouvements"]["exemples_liens"]
            if exemple["ec_no"] == "1"
        )
        self.assertEqual(lien["ec_no_link_cible"], "3")
        self.assertEqual(lien["ec_an_type_cible"], 1)
        self.assertEqual(lien["ec_an_type_cible_libelle"], "Écriture reprise détail")
        self.assertEqual(lien["orientation_lien"], "non_deduite")

    def test_ancien_csv_ec_nolink_origine_reste_compatible(self):
        self._ecrire_tous(schema_legacy=True)

        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertEqual(
            rapport["mouvements"]["exemples_liens"][0]["ec_no_link_cible"],
            "1",
        )

    def test_ec_antype_cible_hors_domaine_est_refuse(self):
        self.tables["06_mouvements_comptes_2_28.csv"][2]["EC_ANTypeCible"] = "5"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any(
            "EC_ANTypeCible hors domaine 0 à 4" in erreur
            for erreur in rapport["erreurs"]
        ))

    def test_libelles_ec_antype_couvrent_le_domaine_documente_sage(self):
        self.assertEqual(
            _decrire_types_an({"0": 1, "1": 2, "2": 3, "3": 4, "4": 5}),
            [
                {"code": 0, "libelle": "Non", "nombre": 1},
                {"code": 1, "libelle": "Écriture reprise détail", "nombre": 2},
                {"code": 2, "libelle": "Écriture reprise solde", "nombre": 3},
                {"code": 3, "libelle": "Écriture d'AN manuel", "nombre": 4},
                {"code": 4, "libelle": "Écriture d'AN résultat", "nombre": 5},
            ],
        )

    def test_ec_nolink_orphelin_est_refuse(self):
        self.tables["06_mouvements_comptes_2_28.csv"][2]["EC_NoLink"] = "999"
        self.tables["06_mouvements_comptes_2_28.csv"][2]["EC_NoLinkCible"] = ""
        self.tables["06_mouvements_comptes_2_28.csv"][2]["EC_ANTypeCible"] = ""
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any(
            "ne référence aucune écriture liée existante dans F_ECRITUREC" in erreur
            for erreur in rapport["erreurs"]
        ))

    def test_ec_nolink_cible_differente_est_refusee(self):
        self.tables["06_mouvements_comptes_2_28.csv"][2]["EC_NoLinkCible"] = "4"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any(
            "EC_NoLinkCible 4 ne correspond pas à EC_NoLink 1" in erreur
            for erreur in rapport["erreurs"]
        ))

    def test_ec_nolink_nul_ne_doit_pas_avoir_de_cible(self):
        self.tables["06_mouvements_comptes_2_28.csv"][0]["EC_NoLinkCible"] = "1"
        self.tables["06_mouvements_comptes_2_28.csv"][0]["EC_ANTypeCible"] = "0"
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)

        self.assertFalse(rapport["controle_source_ok"])
        self.assertTrue(any(
            "EC_NoLinkCible doit être vide lorsque EC_NoLink=0" in erreur
            for erreur in rapport["erreurs"]
        ))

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
        self.assertEqual(
            [ligne["role_source_suggere"] for ligne in lignes],
            ["IMMOBILISATION", "AMORTISSEMENT"],
        )
        self.assertTrue(all(ligne["compte_erp_cible"] == "" for ligne in lignes))
        self.assertTrue(all(ligne["role_comptable_a_valider"] == "" for ligne in lignes))
        self.assertTrue(all(ligne["validation"] == "A_VALIDER" for ligne in lignes))

    def test_modele_mapping_ignore_les_comptes_de_total_non_imputables(self):
        rapport = auditer_dossier_mae(self.dossier)
        rapport["comptes"]["par_code"]["2000000"] = {
            "type": 1, "intitule": "Total immobilisations", "nature": 0,
        }

        lignes = generer_modele_mapping_comptes(rapport)

        codes = {ligne["compte_source_sage"] for ligne in lignes}
        self.assertNotIn("2000000", codes)
        self.assertEqual(codes, {"2450000", "2845000"})

    def test_mapping_valide_classes_2_68_69_79_et_conserve_les_centralisations(self):
        self._ajouter_mouvements_resultat()
        rapport = auditer_dossier_mae(self.dossier)

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        resultat = valider_mapping_comptes(
            rapport, self._mapping_rempli(avec_resultat=True), self._comptes_erp(),
        )

        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertFalse(resultat["import_erp_autorise"])
        self.assertEqual(resultat["nombre_comptes_source"], 5)
        soldes = {
            (ligne["compte_erp_cible"], ligne["ec_ctype"]): ligne
            for ligne in resultat["soldes_par_compte_cible"]
        }
        self.assertEqual(soldes[("2441000", 0)]["solde_debit_moins_credit"], "25000000")
        self.assertEqual(soldes[("2841000", 0)]["solde_debit_moins_credit"], "-5000000")
        self.assertEqual(soldes[("6811000", 0)]["solde_debit_moins_credit"], "1250")
        self.assertEqual(soldes[("6914000", 0)]["solde_debit_moins_credit"], "300")
        self.assertEqual(soldes[("7914000", 0)]["solde_debit_moins_credit"], "-200")

        modele = generer_modele_mapping_comptes(rapport)
        roles = {ligne["compte_source_sage"]: ligne["role_source_suggere"] for ligne in modele}
        self.assertEqual(roles["6811000"], "DOTATION_AMORTISSEMENT")
        self.assertEqual(roles["6914000"], "DOTATION_PROVISION_EXPLOITATION")
        self.assertEqual(roles["7914000"], "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION")

    def test_alias_historique_dotation_est_borne_au_compte_68(self):
        self._ajouter_mouvements_resultat()
        rapport = auditer_dossier_mae(self.dossier)
        lignes = self._mapping_rempli(avec_resultat=True)
        lignes[2]["role_comptable_a_valider"] = "DOTATION"
        resultat = valider_mapping_comptes(rapport, lignes, self._comptes_erp())
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertTrue(any(
            "Alias historique DOTATION" in avertissement
            for avertissement in resultat["avertissements"]
        ))

    def test_mapping_distingue_dotations_exploitation_et_financieres(self):
        self._ajouter_mouvements_resultat()
        code_financier = "6972000"
        self.tables["02_comptes_generaux.csv"].append({
            "CG_Num": code_financier,
            "CG_Type": "0",
            "CG_Intitule": "Dotations aux dépréciations financières",
            "N_Nature": "6",
        })
        self.tables["10_mouvements_comptes_68_69_79.csv"].append({
            "JO_Num": "OD", "EC_No": "8", "EC_NoLink": "0",
            "JM_Date": "2024-01-01", "EC_Jour": "15",
            "EC_Piece": "DOTATION-FINANCIERE", "CG_Num": code_financier,
            "EC_Sens": "0", "EC_Montant": "75", "EC_CType": "0",
            "EC_ANType": "0",
        })
        self.tables["11_soldes_comptes_68_69_79.csv"].append({
            "CG_Num": code_financier, "EC_CType": "0", "nombre_lignes": "1",
            "total_debit": "75", "total_credit": "0",
            "solde_debit_moins_credit": "75", "date_arret": "2025-12-31",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)
        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        modele = generer_modele_mapping_comptes(rapport)
        roles = {ligne["compte_source_sage"]: ligne["role_source_suggere"] for ligne in modele}
        self.assertEqual(roles["6914000"], "DOTATION_PROVISION_EXPLOITATION")
        self.assertEqual(roles[code_financier], "DOTATION_PROVISION_FINANCIERE")

        comptes_erp = self._comptes_erp() + [{
            "numero": code_financier,
            "intitule": "Dotations aux dépréciations financières",
            "actif": True,
        }]
        lignes = self._mapping_rempli(avec_resultat=True)
        lignes[3]["role_comptable_a_valider"] = "DOTATION_PROVISION_EXPLOITATION"
        lignes.append({
            "compte_source_sage": code_financier,
            "compte_erp_cible": code_financier,
            "role_comptable_a_valider": "DOTATION_PROVISION_FINANCIERE",
            "validation": "VALIDE",
        })
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])

        lignes[3]["role_comptable_a_valider"] = "DOTATION_PROVISION_FINANCIERE"
        lignes[-1]["role_comptable_a_valider"] = "DOTATION_PROVISION_EXPLOITATION"
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertFalse(resultat["mapping_valide"])
        texte = "\\n".join(resultat["erreurs"])
        self.assertIn("rôle source attendu DOTATION_PROVISION_EXPLOITATION", texte)
        self.assertIn("rôle source attendu DOTATION_PROVISION_FINANCIERE", texte)

        # Les fichiers déjà validés avec le rôle générique restent lisibles,
        # mais le rapport demande de passer aux rôles précis.
        lignes[3]["role_comptable_a_valider"] = "DOTATION_PROVISION"
        lignes[-1]["role_comptable_a_valider"] = "DOTATION_PROVISION"
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertTrue(any(
            "Alias historique DOTATION_PROVISION" in avertissement
            for avertissement in resultat["avertissements"]
        ))

        # L'alias historique ne permet pas de permuter les cibles 691 et 697.
        lignes[3]["compte_erp_cible"] = "6972000"
        lignes[-1]["compte_erp_cible"] = "6914000"
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertFalse(resultat["mapping_valide"])
        self.assertTrue(any("cible 6972000 incompatible" in erreur for erreur in resultat["erreurs"]))
        lignes[3]["compte_erp_cible"] = "6914000"
        lignes[-1]["compte_erp_cible"] = code_financier

    def test_mapping_distingue_reprises_depreciation_exploitation_et_financieres(self):
        self._ajouter_mouvements_resultat()
        code_financier = "7972000"
        self.tables["02_comptes_generaux.csv"].append({
            "CG_Num": code_financier, "CG_Type": "0",
            "CG_Intitule": "Reprises de dépréciations financières",
            "N_Nature": "7",
        })
        self.tables["10_mouvements_comptes_68_69_79.csv"].append({
            "JO_Num": "OD", "EC_No": "8", "EC_NoLink": "0",
            "JM_Date": "2024-01-01", "EC_Jour": "15",
            "EC_Piece": "REPRISE-FINANCIERE", "CG_Num": code_financier,
            "EC_Sens": "1", "EC_Montant": "75", "EC_CType": "0",
            "EC_ANType": "0",
        })
        self.tables["11_soldes_comptes_68_69_79.csv"].append({
            "CG_Num": code_financier, "EC_CType": "0", "nombre_lignes": "1",
            "total_debit": "0", "total_credit": "75",
            "solde_debit_moins_credit": "-75", "date_arret": "2025-12-31",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(self.dossier)
        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        modele = generer_modele_mapping_comptes(rapport)
        roles = {ligne["compte_source_sage"]: ligne["role_source_suggere"] for ligne in modele}
        self.assertEqual(roles["7914000"], "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION")
        self.assertEqual(roles[code_financier], "REPRISE_PROVISION_DEPRECIATION_FINANCIERE")

        comptes_erp = self._comptes_erp() + [{
            "numero": code_financier,
            "intitule": "Reprises de dépréciations financières",
            "actif": True,
        }]
        lignes = self._mapping_rempli(avec_resultat=True)
        lignes[4]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION"
        lignes.append({
            "compte_source_sage": code_financier,
            "compte_erp_cible": code_financier,
            "role_comptable_a_valider": "REPRISE_PROVISION_DEPRECIATION_FINANCIERE",
            "validation": "VALIDE",
        })
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])

        lignes[4]["role_comptable_a_valider"] = "REPRISE_DEPRECIATION"
        lignes[-1]["role_comptable_a_valider"] = "REPRISE_DEPRECIATION"
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertTrue(any(
            "Alias historique REPRISE_DEPRECIATION" in avertissement
            for avertissement in resultat["avertissements"]
        ))
        lignes[4]["compte_erp_cible"] = code_financier
        lignes[-1]["compte_erp_cible"] = "7914000"
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertFalse(resultat["mapping_valide"])
        self.assertTrue(any("cible 7972000 incompatible" in erreur for erreur in resultat["erreurs"]))
        lignes[4]["compte_erp_cible"] = "7914000"
        lignes[-1]["compte_erp_cible"] = code_financier
        lignes[4]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION"
        lignes[-1]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_FINANCIERE"

        # Les deux natures ne peuvent pas être interverties, même si la cible
        # appartient à la même classe générale 7.
        lignes[4]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_FINANCIERE"
        lignes[-1]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION"
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertFalse(resultat["mapping_valide"])
        texte = "\\n".join(resultat["erreurs"])
        self.assertIn("rôle source attendu REPRISE_PROVISION_DEPRECIATION_EXPLOITATION", texte)
        self.assertIn("rôle source attendu REPRISE_PROVISION_DEPRECIATION_FINANCIERE", texte)

    def test_mapping_mae_refuse_les_roles_generiques_69_798_799(self):
        self._ajouter_mouvements_resultat()
        rapport = auditer_dossier_mae(self.dossier)
        nouveaux = {
            "7980000": {"type": 0, "intitule": "Reprises d'amortissements"},
            "7990000": {"type": 0, "intitule": "Reprises de subventions"},
        }
        rapport["comptes"]["par_code"].update(nouveaux)
        for code, montant in (("7980000", "100"), ("7990000", "50")):
            rapport["mouvements_comptes_resultat"]["par_compte"].append({
                "compte": code,
                "ec_ctype": 0,
                "total_debit": "0",
                "total_credit": montant,
                "solde_debit_moins_credit": str(-Decimal(montant)),
            })
        comptes_erp = self._comptes_erp() + [
            {"numero": code, "intitule": info["intitule"], "actif": True}
            for code, info in nouveaux.items()
        ]
        lignes = self._mapping_rempli(avec_resultat=True)
        lignes[3]["role_comptable_a_valider"] = "DOTATION"
        lignes.extend([
            {
                "compte_source_sage": "7980000",
                "compte_erp_cible": "7980000",
                "role_comptable_a_valider": "REPRISE",
                "validation": "VALIDE",
            },
            {
                "compte_source_sage": "7990000",
                "compte_erp_cible": "7990000",
                "role_comptable_a_valider": "REPRISE",
                "validation": "VALIDE",
            },
        ])

        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)

        self.assertFalse(resultat["mapping_valide"])
        texte = "\\n".join(resultat["erreurs"])
        self.assertIn("rôle source attendu DOTATION_PROVISION_EXPLOITATION ou DOTATION_PROVISION", texte)
        self.assertIn("rôle source attendu REPRISE_AMORTISSEMENT", texte)
        self.assertIn("rôle source attendu REPRISE_SUBVENTION", texte)

        lignes[3]["role_comptable_a_valider"] = "DOTATION_PROVISION"
        lignes[-2]["role_comptable_a_valider"] = "REPRISE_AMORTISSEMENT"
        lignes[-1]["role_comptable_a_valider"] = "REPRISE_SUBVENTION"
        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertFalse(resultat["import_erp_autorise"])

    def test_mapping_incomplet_et_role_incompatible_sont_refuses(self):
        rapport = auditer_dossier_mae(self.dossier)
        lignes = self._mapping_rempli()[:1]
        lignes[0]["role_comptable_a_valider"] = "AMORTISSEMENT"

        resultat = valider_mapping_comptes(rapport, lignes, self._comptes_erp())
        texte = "\n".join(resultat["erreurs"])

        self.assertFalse(resultat["mapping_valide"])
        self.assertIn("rôle source attendu IMMOBILISATION", texte)
        self.assertIn("Mapping absent pour le compte Sage 2845000", texte)

    def test_mapping_refuse_une_ligne_non_validee_humainement(self):
        rapport = auditer_dossier_mae(self.dossier)
        lignes = self._mapping_rempli()
        lignes[0]["validation"] = "A_VALIDER"

        resultat = valider_mapping_comptes(rapport, lignes, self._comptes_erp())

        self.assertFalse(resultat["mapping_valide"])
        self.assertTrue(any(
            "validation doit être VALIDE après revue humaine" in erreur
            for erreur in resultat["erreurs"]
        ))

    def test_mapping_refuse_source_dupliquee_et_source_inconnue(self):
        rapport = auditer_dossier_mae(self.dossier)
        lignes = self._mapping_rempli()
        lignes[1]["compte_source_sage"] = "9990000"
        lignes.append(lignes[0].copy())

        resultat = valider_mapping_comptes(rapport, lignes, self._comptes_erp())
        texte = "\n".join(resultat["erreurs"])

        self.assertFalse(resultat["mapping_valide"])
        self.assertIn("compte source dupliqué 2450000", texte)
        self.assertIn("compte source inconnu 9990000", texte)
        self.assertIn("Mapping absent pour le compte Sage 2845000", texte)

    def test_mapping_refuse_cible_inactive_ou_hors_classe(self):
        rapport = auditer_dossier_mae(self.dossier)
        lignes = self._mapping_rempli()
        lignes[0]["compte_erp_cible"] = "6040000"
        comptes_erp = [
            {"numero": "6040000", "intitule": "Achats", "actif": True},
            {"numero": "2841000", "intitule": "Amortissements", "actif": False},
        ]

        resultat = valider_mapping_comptes(rapport, lignes, comptes_erp)
        texte = "\n".join(resultat["erreurs"])

        self.assertFalse(resultat["mapping_valide"])
        self.assertIn("cible 6040000 incompatible avec le rôle IMMOBILISATION", texte)
        self.assertIn("compte ERP cible inactif 2841000", texte)

    def test_mapping_signale_regroupement_et_separe_ec_ctype(self):
        rapport = auditer_dossier_mae(self.dossier)
        rapport["comptes"]["par_code"]["2460000"] = {
            "type": 0, "intitule": "Autre matériel", "nature": 11,
        }
        rapport["soldes"]["par_compte"].extend([
            {
                "compte": "2450000", "ec_ctype": 1, "nombre_lignes": 1,
                "total_debit": "750", "total_credit": "0",
                "solde_debit_moins_credit": "750",
            },
            {
                "compte": "2460000", "ec_ctype": 0, "nombre_lignes": 1,
                "total_debit": "100", "total_credit": "0",
                "solde_debit_moins_credit": "100",
            },
        ])
        lignes = self._mapping_rempli()
        lignes.append({
            "compte_source_sage": "2460000",
            "compte_erp_cible": "2441000",
            "role_comptable_a_valider": "IMMOBILISATION",
            "validation": "VALIDE",
        })

        resultat = valider_mapping_comptes(rapport, lignes, self._comptes_erp())

        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertTrue(any("Regroupement explicite" in texte for texte in resultat["avertissements"]))
        soldes = {
            (ligne["compte_erp_cible"], ligne["ec_ctype"]): ligne
            for ligne in resultat["soldes_par_compte_cible"]
        }
        self.assertEqual(soldes[("2441000", 0)]["total_debit"], "25000100")
        self.assertEqual(soldes[("2441000", 1)]["total_debit"], "750")

    def test_commande_controle_mapping_rempli_contre_plan_erp_sans_import(self):
        rapport_path = self.dossier / "rapport_mapping.json"
        mapping_path = self.dossier / "mapping_rempli.csv"
        with mapping_path.open("w", encoding="utf-8-sig", newline="") as flux:
            champs = ("compte_source_sage", "compte_erp_cible", "role_comptable_a_valider", "validation")
            ecrivain = csv.DictWriter(flux, fieldnames=champs, delimiter=";")
            ecrivain.writeheader()
            ecrivain.writerows(self._mapping_rempli())

        sortie = StringIO()
        with patch.object(Compte.objects, "values", return_value=self._comptes_erp()):
            call_command(
                "previsualiser_reprise_sage_comptabilite",
                str(self.dossier),
                rapport=str(rapport_path),
                mapping_fourni=str(mapping_path),
                stdout=sortie,
            )

        rapport = json.loads(rapport_path.read_text(encoding="utf-8"))
        self.assertTrue(rapport["mapping_comptes"]["mapping_valide"])
        self.assertFalse(rapport["mapping_comptes"]["import_erp_autorise"])
        self.assertIn("Mapping contrôlé contre le plan comptable ERP", sortie.getvalue())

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
        self.assertEqual(sans_commentaires.count("LEFT JOIN dbo.F_ECRITUREC AS lien"), 2)
        self.assertEqual(sans_commentaires.count("lien.EC_No AS EC_NoLinkCible"), 2)
        self.assertEqual(sans_commentaires.count("lien.EC_ANType AS EC_ANTypeCible"), 2)
        self.assertIn("THROW 51000", sans_commentaires)
        self.assertNotRegex(
            sans_commentaires,
            r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE)\b",
        )
        for champ in ("EC_NoLink", "EC_NoLinkCible", "EC_ANTypeCible", "EC_ANType", "EC_CType", "solde_debit_moins_credit"):
            self.assertIn(champ, sans_commentaires)
        for prefixe in ("68%", "69%", "79%"):
            self.assertIn(f"e.CG_Num LIKE '{prefixe}'", sans_commentaires)
        self.assertIn("12_mouvements_analytiques_68_69_79.csv", script)

    def _rapport_imo_avec_cumul_amortissement(self, cumul="5000000"):
        return {
            "controle_source_ok": True,
            "empreinte_export": "a" * 64,
            "comptes_sources": ["2450000", "2845000"],
            "sections_analytiques_sources": [],
            "sections_analytiques_par_plan": [],
            "valeur_origine_par_compte_immo": {},
            "amortissements_cumules_par_compte": {
                "2845000": {
                    "immobilisations": 1,
                    "cumul_comptabilise_fcfa": cumul,
                    "par_nature": {
                        "ECONOMIQUE": {
                            "immobilisations": 1,
                            "cumul_comptabilise_fcfa": cumul,
                        },
                    },
                },
            },
        }

    def test_cumul_amortissement_imo_est_compare_au_credit_net_mae(self):
        rapport = auditer_dossier_mae(
            self.dossier,
            rapport_immobilisations=self._rapport_imo_avec_cumul_amortissement(),
        )

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        comparatif = rapport["rapprochement_immobilisations"]["amortissements_comptabilises_vs_soldes"]
        self.assertEqual(len(comparatif), 1)
        self.assertEqual(comparatif[0]["compte"], "2845000")
        self.assertEqual(comparatif[0]["cumul_comptabilise_imo_fcfa"], "5000000")
        self.assertEqual(comparatif[0]["solde_mae_credit_net_fcfa"], "5000000")
        self.assertEqual(comparatif[0]["ecart_indicatif_non_conclusif"], "0")
        self.assertEqual(
            comparatif[0]["statut"],
            "COMPARAISON_INDICATIVE_UNIQUE_EC_CTYPE",
        )

    def test_cumuls_amortis_ne_fusionnent_pas_les_ec_ctype(self):
        self.tables["06_mouvements_comptes_2_28.csv"].append({
            "JO_Num": "OD", "EC_No": "5", "EC_NoLink": "0", "JM_Date": "2024-01-01",
            "EC_Jour": "16", "EC_Piece": "AMO-CENTRAL", "CG_Num": "2845000",
            "EC_Sens": "1", "EC_Montant": "500000", "EC_CType": "1", "EC_ANType": "0",
        })
        self.tables["07_soldes_comptes_2_28.csv"].append({
            "CG_Num": "2845000", "EC_CType": "1", "nombre_lignes": "1",
            "total_debit": "0", "total_credit": "500000",
            "solde_debit_moins_credit": "-500000", "date_arret": "2025-12-31",
        })
        self._ecrire_tous()

        rapport = auditer_dossier_mae(
            self.dossier,
            rapport_immobilisations=self._rapport_imo_avec_cumul_amortissement(),
        )

        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        comparatif = rapport["rapprochement_immobilisations"]["amortissements_comptabilises_vs_soldes"][0]
        self.assertEqual(comparatif["statut"], "EC_CTYPE_MULTIPLE_A_SEPARER")
        self.assertIsNone(comparatif["solde_mae_credit_net_fcfa"])
        self.assertIsNone(comparatif["ecart_indicatif_non_conclusif"])
        self.assertEqual({ligne["ec_ctype"] for ligne in comparatif["soldes_mae_par_type"]}, {0, 1})


class ValidationMappingSageBaseERPReelleTests(TestCase):
    """Vérifie la commande contre les comptes d'une base Django réellement migrée."""

    def test_commande_interroge_le_plan_erp_reel_sans_creer_decriture(self):
        Compte.objects.filter(numero__in=["2441000", "2841000"]).delete()
        Compte.objects.bulk_create([
            Compte(numero="2441000", intitule="Matériel de transport", actif=True),
            Compte(numero="2841000", intitule="Amortissements matériel", actif=True),
        ])
        temporaire = tempfile.TemporaryDirectory()
        self.addCleanup(temporaire.cleanup)
        dossier = Path(temporaire.name)
        for nom, colonnes in FICHIERS_MAE_REQUIS.items():
            lignes = []
            if nom == "02_comptes_generaux.csv":
                lignes = [
                    {"CG_Num": "2450000", "CG_Type": "0", "CG_Intitule": "Matériel", "N_Nature": "11"},
                    {"CG_Num": "2845000", "CG_Type": "0", "CG_Intitule": "Amortissement", "N_Nature": "6"},
                ]
            with (dossier / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=list(colonnes), delimiter=";")
                ecrivain.writeheader()
                ecrivain.writerows(lignes)

        mapping_path = dossier / "mapping_rempli.csv"
        with mapping_path.open("w", encoding="utf-8-sig", newline="") as flux:
            champs = ("compte_source_sage", "compte_erp_cible", "role_comptable_a_valider", "validation")
            ecrivain = csv.DictWriter(flux, fieldnames=champs, delimiter=";")
            ecrivain.writeheader()
            ecrivain.writerows([
                {
                    "compte_source_sage": "2450000",
                    "compte_erp_cible": "2441000",
                    "role_comptable_a_valider": "IMMOBILISATION",
                    "validation": "VALIDE",
                },
                {
                    "compte_source_sage": "2845000",
                    "compte_erp_cible": "2841000",
                    "role_comptable_a_valider": "AMORTISSEMENT",
                    "validation": "VALIDE",
                },
            ])

        rapport_path = dossier / "rapport.json"
        sortie = StringIO()
        call_command(
            "previsualiser_reprise_sage_comptabilite",
            str(dossier),
            rapport=str(rapport_path),
            mapping_fourni=str(mapping_path),
            stdout=sortie,
        )

        rapport = json.loads(rapport_path.read_text(encoding="utf-8"))
        self.assertTrue(rapport["controle_source_ok"], rapport["erreurs"])
        self.assertTrue(rapport["mapping_comptes"]["mapping_valide"])
        self.assertEqual(rapport["mapping_comptes"]["nombre_comptes_mappes"], 2)
        self.assertFalse(rapport["import_erp_autorise"])
        self.assertEqual(Compte.objects.filter(numero__in=["2441000", "2841000"]).count(), 2)


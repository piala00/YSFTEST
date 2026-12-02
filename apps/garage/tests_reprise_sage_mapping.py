"""Tests du contrôle explicite des correspondances de comptes Sage."""
import csv
import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from apps.comptabilite.models import Compte
from apps.garage.reprise_sage_mapping import auditer_mapping_comptes


class MappingComptesSageTests(unittest.TestCase):
    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.dossier = Path(self.temporaire.name)
        self.rapport_mae = {
            "controle_source_ok": True,
            "comptes": {
                "par_code": {
                    code: {"type": 0, "intitule": "Compte source " + code}
                    for code in ("2450000", "2451000", "2845000", "2945000", "6811000", "7914000", "4670000")
                }
            },
            "rapprochement_immobilisations": {
                "effectue": True,
                "comptes_sources": ["2450000", "2451000", "2845000", "2945000", "6811000", "7914000", "4670000"],
            },
        }
        self.comptes_erp = [
            {"numero": code, "intitule": "Compte ERP " + code, "actif": True}
            for code in ("2450000", "2845000", "2945000", "6811000", "7914000", "4670000")
        ]
        self.lignes = [
            self._ligne("2450000", "2450000", "IMMOBILISATION"),
            self._ligne("2451000", "2450000", "IMMOBILISATION"),
            self._ligne("2845000", "2845000", "AMORTISSEMENT"),
            self._ligne("2945000", "2945000", "DEPRECIATION"),
            self._ligne("6811000", "6811000", "DOTATION_AMORTISSEMENT"),
            self._ligne("7914000", "7914000", "REPRISE_DEPRECIATION"),
            self._ligne("4670000", "4670000", "AUTRE"),
        ]

    def tearDown(self):
        self.temporaire.cleanup()

    @staticmethod
    def _ligne(source, cible, role, validation="VALIDE"):
        return {
            "compte_source_sage": source,
            "compte_erp_cible": cible,
            "role_comptable_a_valider": role,
            "validation": validation,
        }

    def _ecrire_mapping(self, lignes=None):
        chemin = self.dossier / "mapping.csv"
        with chemin.open("w", encoding="utf-8-sig", newline="") as flux:
            ecrivain = csv.DictWriter(
                flux,
                fieldnames=[
                    "compte_source_sage", "compte_erp_cible",
                    "role_comptable_a_valider", "validation",
                ],
                delimiter=";",
            )
            ecrivain.writeheader()
            ecrivain.writerows(self.lignes if lignes is None else lignes)
        return chemin

    def test_mapping_complet_approuve_et_classes_coherentes(self):
        rapport = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(), self.comptes_erp,
        )
        self.assertTrue(rapport["mapping_valide"], rapport["erreurs"])
        self.assertFalse(rapport["import_erp_autorise"])
        self.assertEqual(rapport["comptes_sources_attendus"], 7)
        self.assertEqual(rapport["comptes_sources_valides"], 7)
        self.assertEqual(rapport["comptes_cibles_distincts"], 6)

    def test_ancien_statut_approuve_reste_compatible(self):
        lignes = [
            {**ligne, "validation": "APPROUVE"}
            for ligne in self.lignes
        ]
        rapport = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(lignes), self.comptes_erp,
        )
        self.assertTrue(rapport["mapping_valide"], rapport["erreurs"])

    def test_mapping_incomplet_est_refuse(self):
        rapport = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(self.lignes[:-1]), self.comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertTrue(any("sans correspondance" in erreur for erreur in rapport["erreurs"]))

    def test_compte_source_duplique_est_refuse(self):
        lignes = self.lignes + [self.lignes[0].copy()]
        rapport = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(lignes), self.comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertTrue(any("source dupliqué" in erreur for erreur in rapport["erreurs"]))

    def test_compte_cible_absent_ou_inactif_est_refuse(self):
        lignes = [ligne.copy() for ligne in self.lignes]
        lignes[0]["compte_erp_cible"] = "2999999"
        comptes = self.comptes_erp + [
            {"numero": "2999999", "intitule": "Compte inactif", "actif": False}
        ]
        rapport = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(lignes), comptes,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertTrue(any("inactif" in erreur for erreur in rapport["erreurs"]))

    def test_role_incompatible_avec_la_classe_source_ou_cible_est_refuse(self):
        lignes = [ligne.copy() for ligne in self.lignes]
        lignes[2]["compte_erp_cible"] = "2450000"
        rapport = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(lignes), self.comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertTrue(any("classe attendue" in erreur for erreur in rapport["erreurs"]))

    def test_compte_source_total_est_refuse(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        rapport_mae["comptes"]["par_code"]["2450000"]["type"] = 1
        rapport = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(), self.comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertTrue(any("non imputable" in erreur for erreur in rapport["erreurs"]))

    def test_mapping_non_approouve_est_refuse(self):
        lignes = [ligne.copy() for ligne in self.lignes]
        lignes[0]["validation"] = "A_VALIDER"
        rapport = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(lignes), self.comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertTrue(any("validation explicite VALIDE requise" in erreur for erreur in rapport["erreurs"]))

    def test_rapport_sans_rapprochement_imo_est_refuse(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        rapport_mae["rapprochement_immobilisations"]["effectue"] = False
        rapport = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(), self.comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertTrue(any("rapport .IMO" in erreur for erreur in rapport["erreurs"]))

    def test_comptes_28_29_mouvementes_absents_de_imo_exigent_mapping(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        for code in ("2810000", "2910000"):
            rapport_mae["comptes"]["par_code"][code] = {
                "type": 0,
                "intitule": "Compte de mouvement " + code,
            }
        rapport_mae["soldes"] = {
            "par_compte": [
                {"compte": "2810000", "ec_ctype": 0, "solde_debit_moins_credit": "-250000"},
                {"compte": "2910000", "ec_ctype": 0, "solde_debit_moins_credit": "-50000"},
            ]
        }
        comptes_erp = self.comptes_erp + [
            {"numero": "2810000", "intitule": "Amortissements", "actif": True},
            {"numero": "2910000", "intitule": "Dépréciations", "actif": True},
        ]

        rapport = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(), comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertEqual(rapport["comptes_sources_mouvements"], 2)
        self.assertTrue(any("2810000" in erreur and "sans correspondance" in erreur for erreur in rapport["erreurs"]))
        self.assertTrue(any("2910000" in erreur and "sans correspondance" in erreur for erreur in rapport["erreurs"]))

        lignes = self.lignes + [
            self._ligne("2810000", "2810000", "AMORTISSEMENT"),
            self._ligne("2910000", "2910000", "DEPRECIATION"),
        ]
        rapport = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertTrue(rapport["mapping_valide"], rapport["erreurs"])
        self.assertEqual(rapport["comptes_sources_attendus"], 9)


    def test_mapping_couvre_dotations_69_et_reprises_798_799(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        nouveaux = {
            "6914000": {"type": 0, "intitule": "Dotations aux dépréciations des immobilisations"},
            "7980000": {"type": 0, "intitule": "Reprises d'amortissements"},
            "7990000": {"type": 0, "intitule": "Reprises de subventions d'investissement"},
        }
        rapport_mae["comptes"]["par_code"].update(nouveaux)
        rapport_mae["rapprochement_immobilisations"]["comptes_sources"].extend(nouveaux)
        comptes_erp = self.comptes_erp + [
            {"numero": code, "intitule": info["intitule"], "actif": True}
            for code, info in nouveaux.items()
        ]
        lignes = self.lignes + [
            self._ligne("6914000", "6914000", "DOTATION_PROVISION"),
            self._ligne("7980000", "7980000", "REPRISE_AMORTISSEMENT"),
            self._ligne("7990000", "7990000", "REPRISE_SUBVENTION"),
        ]

        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )

        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertEqual(resultat["comptes_sources_attendus"], 10)

    def test_mapping_exige_les_comptes_68_69_79_reellement_mouvementes(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        nouveaux = {
            "6914000": {"type": 0, "intitule": "Dotations aux dépréciations"},
            "7980000": {"type": 0, "intitule": "Reprises d'amortissements"},
            "7990000": {"type": 0, "intitule": "Reprises de subventions"},
        }
        rapport_mae["comptes"]["par_code"].update(nouveaux)
        rapport_mae["mouvements_comptes_resultat"] = {
            "par_compte": [
                {"compte": code, "ec_ctype": 0, "solde_debit_moins_credit": "100"}
                for code in ("6811000", "6914000", "7914000", "7980000", "7990000")
            ]
        }
        comptes_erp = self.comptes_erp + [
            {"numero": code, "intitule": info["intitule"], "actif": True}
            for code, info in nouveaux.items()
        ]

        rapport = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(), comptes_erp,
        )
        self.assertFalse(rapport["mapping_valide"])
        self.assertEqual(rapport["comptes_sources_mouvements_resultat"], 5)
        for code in ("6914000", "7980000", "7990000"):
            self.assertTrue(any(code in erreur and "sans correspondance" in erreur for erreur in rapport["erreurs"]))

        lignes = self.lignes + [
            self._ligne("6914000", "6914000", "DOTATION_PROVISION"),
            self._ligne("7980000", "7980000", "REPRISE_AMORTISSEMENT"),
            self._ligne("7990000", "7990000", "REPRISE_SUBVENTION"),
        ]
        rapport = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertTrue(rapport["mapping_valide"], rapport["erreurs"])
        self.assertEqual(rapport["comptes_sources_attendus"], 10)
    def test_roles_generiques_sont_refuses_pour_69_798_799(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        nouveaux = {
            "6914000": {"type": 0, "intitule": "Dotations aux dépréciations"},
            "7980000": {"type": 0, "intitule": "Reprises d'amortissements"},
            "7990000": {"type": 0, "intitule": "Reprises de subventions"},
        }
        rapport_mae["comptes"]["par_code"].update(nouveaux)
        rapport_mae["rapprochement_immobilisations"]["comptes_sources"].extend(nouveaux)
        comptes_erp = self.comptes_erp + [
            {"numero": code, "intitule": info["intitule"], "actif": True}
            for code, info in nouveaux.items()
        ]
        generiques = self.lignes + [
            self._ligne("6914000", "6914000", "DOTATION"),
            self._ligne("7980000", "7980000", "REPRISE"),
            self._ligne("7990000", "7990000", "REPRISE"),
        ]

        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(generiques), comptes_erp,
        )

        self.assertFalse(resultat["mapping_valide"])
        texte = "\\n".join(resultat["erreurs"])
        self.assertIn("rôle source attendu DOTATION_PROVISION_EXPLOITATION ou DOTATION_PROVISION", texte)
        self.assertIn("rôle source attendu REPRISE_AMORTISSEMENT", texte)
        self.assertIn("rôle source attendu REPRISE_SUBVENTION", texte)

        precis = self.lignes + [
            self._ligne("6914000", "6914000", "DOTATION_PROVISION"),
            self._ligne("7980000", "7980000", "REPRISE_AMORTISSEMENT"),
            self._ligne("7990000", "7990000", "REPRISE_SUBVENTION"),
        ]
        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(precis), comptes_erp,
        )
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertEqual(resultat["comptes_sources_attendus"], 10)

    def test_dotations_691_et_697_sont_distinctes_et_alias_historique_borne(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        nouveaux = {
            "6914000": {"type": 0, "intitule": "Dotations aux dépréciations d'exploitation"},
            "6972000": {"type": 0, "intitule": "Dotations aux dépréciations financières"},
        }
        rapport_mae["comptes"]["par_code"].update(nouveaux)
        rapport_mae["rapprochement_immobilisations"]["comptes_sources"].extend(nouveaux)
        comptes_erp = self.comptes_erp + [
            {"numero": code, "intitule": info["intitule"], "actif": True}
            for code, info in nouveaux.items()
        ]
        lignes = self.lignes + [
            self._ligne("6914000", "6914000", "DOTATION_PROVISION_EXPLOITATION"),
            self._ligne("6972000", "6972000", "DOTATION_PROVISION_FINANCIERE"),
        ]

        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])

        lignes[7]["role_comptable_a_valider"] = "DOTATION_PROVISION"
        lignes[8]["role_comptable_a_valider"] = "DOTATION_PROVISION"
        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertTrue(any(
            "Alias historique DOTATION_PROVISION" in avertissement
            for avertissement in resultat["avertissements"]
        ))

        # Un alias générique ne peut pas croiser les racines 691 et 697.
        lignes[7]["compte_erp_cible"] = "6972000"
        lignes[8]["compte_erp_cible"] = "6914000"
        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertFalse(resultat["mapping_valide"])
        self.assertTrue(any("compte ERP 6972000" in erreur for erreur in resultat["erreurs"]))
        lignes[7]["compte_erp_cible"] = "6914000"
        lignes[8]["compte_erp_cible"] = "6972000"

        lignes[7]["role_comptable_a_valider"] = "DOTATION_PROVISION_FINANCIERE"
        lignes[8]["role_comptable_a_valider"] = "DOTATION_PROVISION_EXPLOITATION"
        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertFalse(resultat["mapping_valide"])
        texte = "\\n".join(resultat["erreurs"])
        self.assertIn("rôle source attendu DOTATION_PROVISION_EXPLOITATION", texte)
        self.assertIn("rôle source attendu DOTATION_PROVISION_FINANCIERE", texte)

    def test_roles_791_et_797_sont_distincts_et_non_interchangeables(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        code_financier = "7972000"
        rapport_mae["comptes"]["par_code"][code_financier] = {
            "type": 0, "intitule": "Reprises de dépréciations financières",
        }
        rapport_mae["rapprochement_immobilisations"]["comptes_sources"].append(code_financier)
        comptes_erp = self.comptes_erp + [{
            "numero": code_financier, "intitule": "Reprises financières", "actif": True,
        }]
        lignes = [ligne.copy() for ligne in self.lignes]
        lignes[5]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION"
        lignes.append(self._ligne(
            code_financier, code_financier,
            "REPRISE_PROVISION_DEPRECIATION_FINANCIERE",
        ))

        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])

        lignes[5]["role_comptable_a_valider"] = "REPRISE_DEPRECIATION"
        lignes[-1]["role_comptable_a_valider"] = "REPRISE_DEPRECIATION"
        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertTrue(any(
            "Alias historique REPRISE_DEPRECIATION" in avertissement
            for avertissement in resultat["avertissements"]
        ))
        lignes[5]["compte_erp_cible"] = code_financier
        lignes[-1]["compte_erp_cible"] = "7914000"
        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertFalse(resultat["mapping_valide"])
        self.assertTrue(any("compte ERP 7972000" in erreur for erreur in resultat["erreurs"]))
        lignes[5]["compte_erp_cible"] = "7914000"
        lignes[-1]["compte_erp_cible"] = code_financier

        lignes[5]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_FINANCIERE"
        lignes[-1]["role_comptable_a_valider"] = "REPRISE_PROVISION_DEPRECIATION_EXPLOITATION"
        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )
        self.assertFalse(resultat["mapping_valide"])
        texte = "\\n".join(resultat["erreurs"])
        self.assertIn("rôle source attendu REPRISE_PROVISION_DEPRECIATION_EXPLOITATION", texte)
        self.assertIn("rôle source attendu REPRISE_PROVISION_DEPRECIATION_FINANCIERE", texte)

    def test_alias_historique_dotation_est_borne_au_compte_68(self):
        lignes = [ligne.copy() for ligne in self.lignes]
        lignes[4]["role_comptable_a_valider"] = "DOTATION"
        resultat = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(lignes), self.comptes_erp,
        )
        self.assertTrue(resultat["mapping_valide"], resultat["erreurs"])
        self.assertTrue(any(
            "Alias historique DOTATION" in avertissement
            for avertissement in resultat["avertissements"]
        ))

    def test_dotation_provision_ne_peut_pas_utiliser_un_compte_68(self):
        lignes = [ligne.copy() for ligne in self.lignes]
        lignes[4]["role_comptable_a_valider"] = "DOTATION_PROVISION"

        resultat = auditer_mapping_comptes(
            self.rapport_mae, self._ecrire_mapping(lignes), self.comptes_erp,
        )

        self.assertFalse(resultat["mapping_valide"])
        self.assertTrue(any("rôle DOTATION_PROVISION" in erreur for erreur in resultat["erreurs"]))

    def test_reprises_798_et_799_ne_sont_pas_confondue_avec_les_reprises_791_797(self):
        rapport_mae = json.loads(json.dumps(self.rapport_mae))
        nouveaux = {
            "7980000": {"type": 0, "intitule": "Reprises d'amortissements"},
            "7990000": {"type": 0, "intitule": "Reprises de subventions"},
        }
        rapport_mae["comptes"]["par_code"].update(nouveaux)
        rapport_mae["rapprochement_immobilisations"]["comptes_sources"].extend(nouveaux)
        comptes_erp = self.comptes_erp + [
            {"numero": code, "intitule": info["intitule"], "actif": True}
            for code, info in nouveaux.items()
        ]
        lignes = self.lignes + [
            self._ligne("7980000", "7980000", "REPRISE_DEPRECIATION"),
            self._ligne("7990000", "7990000", "REPRISE_DEPRECIATION"),
        ]

        resultat = auditer_mapping_comptes(
            rapport_mae, self._ecrire_mapping(lignes), comptes_erp,
        )

        self.assertFalse(resultat["mapping_valide"])
        texte = "\n".join(resultat["erreurs"])
        self.assertIn("rôle REPRISE_DEPRECIATION", texte)

class CommandeMappingComptesSageTests(TestCase):
    def test_commande_produit_un_rapport_sans_autoriser_import(self):
        with tempfile.TemporaryDirectory() as temporaire:
            dossier = Path(temporaire)
            compte = Compte.objects.create(numero="2450000", intitule="Matériel roulant", actif=True)
            rapport_mae = {
                "controle_source_ok": True,
                "comptes": {"par_code": {"2450000": {"type": 0, "intitule": "Matériel"}}},
                "rapprochement_immobilisations": {"effectue": True, "comptes_sources": ["2450000"]},
            }
            rapport_path = dossier / "rapport_mae.json"
            rapport_path.write_text(json.dumps(rapport_mae), encoding="utf-8")
            mapping_path = dossier / "mapping.csv"
            with mapping_path.open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(
                    flux,
                    fieldnames=[
                        "compte_source_sage", "compte_erp_cible",
                        "role_comptable_a_valider", "validation",
                    ],
                    delimiter=";",
                )
                ecrivain.writeheader()
                ecrivain.writerow({
                    "compte_source_sage": "2450000",
                    "compte_erp_cible": str(compte.numero),
                    "role_comptable_a_valider": "IMMOBILISATION",
                    "validation": "APPROUVE",
                })
            resultat_path = dossier / "resultat.json"
            sortie = StringIO()
            call_command(
                "valider_mapping_reprise_sage_immobilisations",
                str(rapport_path), str(mapping_path),
                rapport=str(resultat_path), stdout=sortie,
            )
            resultat = json.loads(resultat_path.read_text(encoding="utf-8"))
            self.assertTrue(resultat["mapping_valide"])
            self.assertFalse(resultat["import_erp_autorise"])
            self.assertIn("Import toujours désactivé", sortie.getvalue())

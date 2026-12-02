"""Tests transactionnels et idempotents de la reprise Sage des immobilisations."""
import csv
import tempfile
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from apps.comptabilite.models import Compte, Ecriture, Journal
from apps.garage.models_magasin import (
    DotationAmortissement, Immobilisation, calculer_dotation,
    comptabiliser_dotation, comptabiliser_ajustement_depreciation,
    comptabiliser_sortie, enregistrer_cession,
)
from apps.garage.models_reprise_sage import RepriseSageImmobilisation
from apps.garage.reprise_sage_csv import FICHIERS_REQUIS, auditer_dossier, empreinte_export_csv
from apps.garage.reprise_sage_mae import FICHIERS_MAE_REQUIS
from apps.garage.reprise_sage_import import (
    _empreinte_erp_fiche, importer_immobilisations_sage,
)


CHAMPS_SUPPLEMENTAIRES = {
    "16_lieux.csv": ("LI_Intitule", "LI_Ville"),
    "18_immobilisations.csv": (
        "IM_DateAcq", "IM_DateServ", "IM_TypeImmo", "IM_Immatriculation",
        "IM_Residuel", "IM_Residu", "IM_ModeAmort01", "IM_Depart01",
        "IM_Prorata01", "IM_NbAnnee01", "IM_NbMois01", "IM_BaseAmort01",
        "IM_CodeRattache",
    ),
}


class RepriseSageImmobilisationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)
        cls.compte_immo = Compte.objects.get_or_create(
            numero="244", defaults={"intitule": "Matériel et mobilier"},
        )[0]
        cls.compte_amort = Compte.objects.get_or_create(
            numero="2844", defaults={"intitule": "Amortissements du matériel"},
        )[0]
        cls.compte_dotation = Compte.objects.get_or_create(
            numero="6813", defaults={"intitule": "Dotations aux amortissements"},
        )[0]
        cls.journal_od = Journal.objects.get(code="OD")

    def setUp(self):
        self.temporaire = tempfile.TemporaryDirectory()
        self.dossier = Path(self.temporaire.name)
        self.dossier_mae = self.dossier / "mae"
        self.dossier_mae.mkdir()
        self.tables = {nom: [] for nom in FICHIERS_REQUIS}
        self.tables["13_familles.csv"] = [{
            "FA_CodeFamille": "MATERIEL",
            "FA_AEImmo": "244",
            "FA_Compte01": "2844",
            "FA_Compte02": "6813",
        }]
        self.tables["16_lieux.csv"] = [{
            "LI_No": "1", "LI_Intitule": "Garage principal", "LI_Ville": "Bertoua",
        }]
        self.tables["18_immobilisations.csv"] = [self._bien()]
        self.tables["21_numeros_serie.csv"] = [{
            "IM_Code": "BUS-001", "IM_NoSerie": "SERIE-001",
        }]
        self.tables["22_plans_amortissement.csv"] = [{
            "IM_Code": "BUS-001", "IA_TypeAmo": "0", "IA_Annee": "2024", "IA_Taux": "20",
        }]
        self.tables["26_dotations.csv"] = [{
            "IM_Code": "BUS-001", "DO_TypeAmo": "0", "DO_DebutExo": "2024-01-01",
            "DO_FinExo": "2024-12-31", "DO_Etat": "1", "DO_EtatOrig": "1",
            "DO_MajCpta": "1", "DO_ValDeb": "12500000", "DO_Dotation": "2500000",
            "CE_No": "0", "DO_DateDeb": "2024-01-01", "DO_DateFin": "2024-12-31",
        }]
        self.tables["28_historiques.csv"] = [{
            "IM_Code": "BUS-001", "IH_Date": "2024-01-01", "IH_Type": "0",
            "IH_DateDeb": "2024-01-01", "IH_No": "1",
            "IH_ValPrec": "0", "IH_ValNouv": "12500000",
            "IH_VNC01": "12500000", "IH_VNC02": "12500000",
            "IH_ImmoAnc": "244", "IH_AmoAnc": "2844",
            "IH_MajCpta": "1", "IH_IFRS": "0",
        }]
        self._ecrire_tables()
        self.mapping = self.dossier / "mapping.csv"
        self._ecrire_mapping()

    def tearDown(self):
        self.temporaire.cleanup()

    @staticmethod
    def _bien(**modifications):
        ligne = {
            "IM_Code": "BUS-001",
            "IM_Intitule": "Autocar",
            "FA_CodeFamille": "MATERIEL",
            "LI_No": "1",
            "IM_ValAcq": "12500000",
            "IM_CptImmo": "244",
            "IM_Compte01": "2844",
            "IM_Compte02": "6813",
            "IM_DateAcq": "2024-01-01",
            "IM_DateServ": "2024-01-01",
            "IM_TypeImmo": "0",
            "IM_Immatriculation": "",
            "IM_Residuel": "0",
            "IM_Residu": "0",
            "IM_ModeAmort01": "0",
            "IM_Depart01": "1",
            "IM_Prorata01": "0",
            "IM_NbAnnee01": "5",
            "IM_NbMois01": "0",
            "IM_BaseAmort01": "12500000",
            "IM_CodeRattache": "",
        }
        ligne.update(modifications)
        return ligne

    def _ecrire_tables(self):
        for nom, colonnes in FICHIERS_REQUIS.items():
            champs = list(colonnes) + list(CHAMPS_SUPPLEMENTAIRES.get(nom, ()))
            with (self.dossier / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=champs, delimiter=";")
                ecrivain.writeheader()
                ecrivain.writerows(self.tables[nom])

    def _rapports(self):
        rapport_imo = auditer_dossier(self.dossier)
        self.assertTrue(rapport_imo["controle_source_ok"], rapport_imo["erreurs"])
        for nom, colonnes in FICHIERS_MAE_REQUIS.items():
            with (self.dossier_mae / nom).open("w", encoding="utf-8-sig", newline="") as flux:
                ecrivain = csv.DictWriter(flux, fieldnames=colonnes, delimiter=";")
                ecrivain.writeheader()
        comptes = {
            code: {"type": 0, "intitule": f"Compte Sage {code}"}
            for code in rapport_imo["comptes_sources"]
        }
        rapport_mae = {
            "controle_source_ok": True,
            "dossier": str(self.dossier_mae),
            "empreinte_export": empreinte_export_csv(self.dossier_mae, tuple(FICHIERS_MAE_REQUIS)),
            "comptes": {"par_code": comptes},
            "rapprochement_immobilisations": {
                "effectue": True,
                "empreinte_imo": rapport_imo["empreinte_export"],
                "comptes_sources": rapport_imo["comptes_sources"],
            },
        }
        return rapport_imo, rapport_mae

    def _ecrire_mapping(self):
        rapport_imo = auditer_dossier(self.dossier)
        roles = {"244": "IMMOBILISATION", "2844": "AMORTISSEMENT", "6813": "DOTATION_AMORTISSEMENT"}
        cibles = {
            "244": self.compte_immo.numero,
            "2844": self.compte_amort.numero,
            "6813": self.compte_dotation.numero,
        }
        with self.mapping.open("w", encoding="utf-8-sig", newline="") as flux:
            champs = [
                "compte_source_sage", "compte_erp_cible",
                "role_comptable_a_valider", "validation",
            ]
            ecrivain = csv.DictWriter(flux, fieldnames=champs, delimiter=";")
            ecrivain.writeheader()
            for code in rapport_imo["comptes_sources"]:
                ecrivain.writerow({
                    "compte_source_sage": code,
                    "compte_erp_cible": cibles[code],
                    "role_comptable_a_valider": roles[code],
                    "validation": "VALIDE",
                })

    def _importer(self, appliquer=False):
        rapport_imo, rapport_mae = self._rapports()
        return importer_immobilisations_sage(
            self.dossier, rapport_imo, rapport_mae, self.mapping,
            "GTC-IMO-TEST", appliquer=appliquer,
        )

    def test_simulation_ne_cree_ni_fiche_ni_lien(self):
        resultat = self._importer()
        self.assertTrue(resultat["import_fiches_erp_autorise"], resultat["erreurs"])
        self.assertEqual(resultat["crees"], 1)
        self.assertEqual(Immobilisation.objects.count(), 0)
        self.assertEqual(RepriseSageImmobilisation.objects.count(), 0)
        self.assertFalse(resultat["import_comptable_autorise"])

    def test_rapport_imo_perime_est_refuse_meme_si_nombre_et_comptes_sont_inchanges(self):
        rapport_imo, rapport_mae = self._rapports()
        self.tables["18_immobilisations.csv"][0]["IM_Intitule"] = "Autocar modifié"
        self._ecrire_tables()

        resultat = importer_immobilisations_sage(
            self.dossier, rapport_imo, rapport_mae, self.mapping,
            "GTC-IMO-TEST", appliquer=True,
        )

        self.assertFalse(resultat["import_fiches_erp_autorise"])
        self.assertTrue(any("empreinte SHA-256 différente" in e for e in resultat["erreurs"]))
        self.assertEqual(Immobilisation.objects.count(), 0)
        self.assertEqual(RepriseSageImmobilisation.objects.count(), 0)

    def test_rapport_mae_rapproche_d_un_autre_export_imo_est_refuse(self):
        rapport_imo, rapport_mae = self._rapports()
        rapport_mae["rapprochement_immobilisations"]["empreinte_imo"] = "c" * 64

        resultat = importer_immobilisations_sage(
            self.dossier, rapport_imo, rapport_mae, self.mapping,
            "GTC-IMO-TEST", appliquer=True,
        )

        self.assertFalse(resultat["import_fiches_erp_autorise"])
        self.assertTrue(any("autre export .IMO" in e for e in resultat["erreurs"]))
        self.assertEqual(Immobilisation.objects.count(), 0)

    def test_rapport_mae_perime_est_refuse_si_un_csv_change_apres_le_controle(self):
        rapport_imo, rapport_mae = self._rapports()
        with (self.dossier_mae / "02_comptes_generaux.csv").open("a", encoding="utf-8") as flux:
            flux.write("9999999;0;Compte ajouté après contrôle;0\\n")

        resultat = importer_immobilisations_sage(
            self.dossier, rapport_imo, rapport_mae, self.mapping,
            "GTC-IMO-TEST", appliquer=True,
        )

        self.assertFalse(resultat["import_fiches_erp_autorise"])
        self.assertTrue(any("rapport .MAE ne correspond plus exactement" in e for e in resultat["erreurs"]))
        self.assertEqual(Immobilisation.objects.count(), 0)
        self.assertEqual(RepriseSageImmobilisation.objects.count(), 0)

    def test_import_cree_fiche_lien_et_historique_sans_ecriture(self):
        ecritures_avant = Ecriture.objects.count()
        resultat = self._importer(appliquer=True)
        self.assertEqual(resultat["statut"], "IMPORT_FICHES_REUSSI", resultat["erreurs"])
        fiche = Immobilisation.objects.get()
        lien = RepriseSageImmobilisation.objects.get()
        self.assertEqual(fiche.designation, "Autocar")
        self.assertEqual(fiche.valeur_origine, 12500000)
        self.assertEqual(fiche.compte_immobilisation, self.compte_immo)
        self.assertTrue(fiche.reprise_sage_a_rapprocher)
        self.assertIsNone(fiche.compte_amortissement_id)
        self.assertIsNone(fiche.compte_dotation_id)
        self.assertIsNone(fiche.journal_id)
        self.assertIsNone(fiche.duree_mois)
        self.assertEqual(fiche.reference_serie, "SERIE-001")
        self.assertEqual(fiche.emplacement, "Garage principal — Bertoua")
        self.assertEqual(lien.source_code, "BUS-001")
        self.assertEqual(len(lien.donnees_source["historiques"]), 1)
        self.assertEqual(len(lien.donnees_source["dotations"]), 1)
        self.assertEqual(Ecriture.objects.count(), ecritures_avant)
        self.assertEqual(DotationAmortissement.objects.count(), 0)
        self.assertIsNone(fiche.ecriture_acquisition_id)
        self.assertEqual(resultat["ecritures_comptables_creees"], 0)
        self.assertEqual(resultat["empreinte_source_imo"], auditer_dossier(self.dossier)["empreinte_export"])
        empreinte_mae_attendue = empreinte_export_csv(
            self.dossier_mae, tuple(FICHIERS_MAE_REQUIS),
        )
        self.assertEqual(len(empreinte_mae_attendue), 64)
        self.assertEqual(resultat["empreinte_source_mae"], empreinte_mae_attendue)

    def test_rattachement_sage_est_resolu_apres_creation_du_lot_et_idempotent(self):
        parent = self._bien(
            IM_Code="BUS-PRINCIPAL", IM_Intitule="Autocar principal",
        )
        enfant = self._bien(
            IM_Code="MOTEUR-001", IM_Intitule="Moteur", IM_CodeRattache="BUS-PRINCIPAL",
        )
        self.tables["18_immobilisations.csv"] = [enfant, parent]
        self.tables["21_numeros_serie.csv"][0]["IM_Code"] = "MOTEUR-001"
        self.tables["22_plans_amortissement.csv"][0]["IM_Code"] = "MOTEUR-001"
        self.tables["26_dotations.csv"][0]["IM_Code"] = "MOTEUR-001"
        self.tables["28_historiques.csv"][0]["IM_Code"] = "MOTEUR-001"
        self._ecrire_tables()

        premier = self._importer(appliquer=True)

        self.assertEqual(premier["statut"], "IMPORT_FICHES_REUSSI", premier["erreurs"])
        lien_enfant = RepriseSageImmobilisation.objects.get(source_code="MOTEUR-001")
        lien_parent = RepriseSageImmobilisation.objects.get(source_code="BUS-PRINCIPAL")
        self.assertEqual(
            lien_enfant.immobilisation.immobilisation_principale_id,
            lien_parent.immobilisation_id,
        )
        self.assertIsNone(lien_parent.immobilisation.immobilisation_principale_id)

        second = self._importer(appliquer=True)
        self.assertEqual(second["deja_importees"], 2)
        self.assertEqual(second["rattachements_modifies"], 0)

    def test_rattachement_sage_peut_utiliser_un_principal_importe_dans_un_lot_precedent(self):
        parent = self._bien(IM_Code="BUS-PRINCIPAL", IM_Intitule="Autocar principal")
        self.tables["18_immobilisations.csv"] = [parent]
        for nom in ("21_numeros_serie.csv", "22_plans_amortissement.csv", "26_dotations.csv", "28_historiques.csv"):
            self.tables[nom] = []
        self._ecrire_tables()
        self.assertEqual(self._importer(appliquer=True)["crees"], 1)

        enfant = self._bien(
            IM_Code="MOTEUR-001", IM_Intitule="Moteur", IM_CodeRattache="BUS-PRINCIPAL",
        )
        self.tables["18_immobilisations.csv"] = [enfant]
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)

        self.assertEqual(resultat["statut"], "IMPORT_FICHES_REUSSI", resultat["erreurs"])
        lien_enfant = RepriseSageImmobilisation.objects.get(source_code="MOTEUR-001")
        lien_parent = RepriseSageImmobilisation.objects.get(source_code="BUS-PRINCIPAL")
        self.assertEqual(
            lien_enfant.immobilisation.immobilisation_principale_id,
            lien_parent.immobilisation_id,
        )

    def test_chaine_de_rattachement_existante_incomplete_est_refusee(self):
        parent = self._bien(
            IM_Code="BUS-PRINCIPAL", IM_Intitule="Autocar principal",
        )
        self.tables["18_immobilisations.csv"] = [parent]
        for nom in (
            "21_numeros_serie.csv", "22_plans_amortissement.csv",
            "26_dotations.csv", "28_historiques.csv",
        ):
            self.tables[nom] = []
        self._ecrire_tables()

        premier = self._importer(appliquer=True)
        self.assertEqual(premier["statut"], "IMPORT_FICHES_REUSSI", premier["erreurs"])

        lien_parent = RepriseSageImmobilisation.objects.get(source_code="BUS-PRINCIPAL")
        lien_parent.donnees_source["immobilisation"]["IM_CodeRattache"] = "ROOT-ABSENT"
        lien_parent.save(update_fields=["donnees_source", "modifie_le"])

        enfant = self._bien(
            IM_Code="MOTEUR-001",
            IM_Intitule="Moteur",
            IM_CodeRattache="BUS-PRINCIPAL",
        )
        self.tables["18_immobilisations.csv"] = [enfant]
        self._ecrire_tables()

        resultat = self._importer(appliquer=True)

        self.assertFalse(resultat["import_fiches_erp_autorise"])
        self.assertTrue(
            any("chaîne de rattachement incomplète" in erreur for erreur in resultat["erreurs"]),
            resultat["erreurs"],
        )
        self.assertEqual(Immobilisation.objects.count(), 1)
        self.assertFalse(
            RepriseSageImmobilisation.objects.filter(source_code="MOTEUR-001").exists()
        )

    def test_rattachements_sage_cycliques_ou_trop_profonds_sont_refuses_avant_ecriture(self):
        a = self._bien(IM_Code="IMM-A", IM_Intitule="Bien A", IM_CodeRattache="IMM-B")
        b = self._bien(IM_Code="IMM-B", IM_Intitule="Bien B", IM_CodeRattache="IMM-A")
        self.tables["18_immobilisations.csv"] = [a, b]
        for nom in ("21_numeros_serie.csv", "22_plans_amortissement.csv", "26_dotations.csv", "28_historiques.csv"):
            self.tables[nom] = []
        self._ecrire_tables()
        cycle = self._importer(appliquer=True)
        self.assertFalse(cycle["import_fiches_erp_autorise"])
        self.assertTrue(any("cycle détecté" in erreur for erreur in cycle["erreurs"]))
        self.assertEqual(Immobilisation.objects.count(), 0)

        chaine = []
        for index in range(12):
            parent_code = f"IMM-{index + 1:02d}" if index < 11 else ""
            chaine.append(self._bien(
                IM_Code=f"IMM-{index:02d}",
                IM_Intitule=f"Bien {index:02d}",
                IM_CodeRattache=parent_code,
            ))
        self.tables["18_immobilisations.csv"] = chaine
        self._ecrire_tables()
        profondeur = self._importer(appliquer=True)
        self.assertFalse(profondeur["import_fiches_erp_autorise"])
        self.assertTrue(any("dépasse la limite de 10 niveaux" in erreur for erreur in profondeur["erreurs"]))
        self.assertEqual(Immobilisation.objects.count(), 0)

    def test_ancien_lien_est_migre_vers_empreinte_avec_rattachement_sans_faux_conflit(self):
        self._importer(appliquer=True)
        lien = RepriseSageImmobilisation.objects.get()
        lien.donnees_source["version_importeur"] = 1
        lien.empreinte_erp = _empreinte_erp_fiche(
            lien.immobilisation, inclure_rattachement=False,
        )
        lien.save(update_fields=["donnees_source", "empreinte_erp", "modifie_le"])

        resultat = self._importer(appliquer=True)

        self.assertEqual(resultat["statut"], "IMPORT_FICHES_REUSSI", resultat["erreurs"])
        self.assertEqual(resultat["mises_a_jour"], 1)
        lien.refresh_from_db()
        self.assertEqual(lien.donnees_source["version_importeur"], 2)

    def test_reimport_identique_est_idempotent(self):
        premier = self._importer(appliquer=True)
        second = self._importer(appliquer=True)
        self.assertEqual(premier["crees"], 1)
        self.assertEqual(second["deja_importees"], 1)
        self.assertEqual(Immobilisation.objects.count(), 1)
        self.assertEqual(RepriseSageImmobilisation.objects.count(), 1)

    def test_source_modifiee_met_a_jour_une_fiche_non_modifiee_dans_erp(self):
        self._importer(appliquer=True)
        self.tables["18_immobilisations.csv"][0]["IM_Intitule"] = "Autocar révisé"
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)
        fiche = Immobilisation.objects.get()
        self.assertEqual(resultat["mises_a_jour"], 1, resultat["erreurs"])
        self.assertEqual(fiche.designation, "Autocar révisé")

    def test_modification_manuelle_erp_bloque_une_mise_a_jour_source(self):
        self._importer(appliquer=True)
        fiche = Immobilisation.objects.get()
        fiche.designation = "Désignation saisie manuellement"
        fiche.save(update_fields=["designation"])
        self.tables["18_immobilisations.csv"][0]["IM_Intitule"] = "Autocar révisé"
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)
        fiche.refresh_from_db()
        self.assertFalse(resultat["import_fiches_erp_autorise"])
        self.assertTrue(any("modifiée depuis le dernier import" in e for e in resultat["erreurs"]))
        self.assertEqual(fiche.designation, "Désignation saisie manuellement")

    def test_plan_degressif_et_dotations_sont_conserves_sans_activation_comptable(self):
        self.tables["18_immobilisations.csv"][0]["IM_ModeAmort01"] = "1"
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)
        self.assertEqual(resultat["crees"], 1, resultat["erreurs"])
        fiche = Immobilisation.objects.get()
        lien = RepriseSageImmobilisation.objects.get()
        self.assertIsNone(fiche.compte_amortissement_id)
        self.assertIsNone(fiche.compte_dotation_id)
        self.assertIsNone(fiche.duree_mois)
        self.assertEqual(lien.donnees_source["immobilisation"]["IM_ModeAmort01"], "1")
        self.assertEqual(len(lien.donnees_source["dotations"]), 1)

    def test_vehicule_sage_sans_correspondance_erp_est_refuse(self):
        self.tables["18_immobilisations.csv"][0]["IM_Immatriculation"] = "LT-001"
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)
        self.assertFalse(resultat["import_fiches_erp_autorise"])
        self.assertTrue(any("véhicule LT-001 absent" in e for e in resultat["erreurs"]))
        self.assertEqual(Immobilisation.objects.count(), 0)

    def test_comptes_de_plan_et_de_famille_sont_conserves_sans_affectation_automatique(self):
        self.tables["18_immobilisations.csv"][0]["IM_Compte01"] = ""
        self.tables["18_immobilisations.csv"][0]["IM_Compte02"] = ""
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)
        self.assertEqual(resultat["crees"], 1, resultat["erreurs"])
        fiche = Immobilisation.objects.get()
        lien = RepriseSageImmobilisation.objects.get()
        self.assertIsNone(fiche.compte_amortissement_id)
        self.assertIsNone(fiche.compte_dotation_id)
        self.assertTrue(any(row["compte_source_sage"] == "2844" for row in lien.donnees_source["mapping_comptes"]))
        self.assertTrue(any(row["compte_source_sage"] == "6813" for row in lien.donnees_source["mapping_comptes"]))

    def test_bien_non_amortissable_conserve_sa_date_de_mise_en_service(self):
        self.tables["18_immobilisations.csv"][0].update({
            "IM_ModeAmort01": "", "IM_Depart01": "", "IM_Prorata01": "",
            "IM_NbAnnee01": "0", "IM_NbMois01": "0", "IM_BaseAmort01": "0",
            "IM_Compte01": "", "IM_Compte02": "",
        })
        self.tables["22_plans_amortissement.csv"] = []
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)
        self.assertEqual(resultat["crees"], 1, resultat["erreurs"])
        fiche = Immobilisation.objects.get()
        self.assertEqual(fiche.date_mise_en_service.isoformat(), "2024-01-01")
        self.assertIsNone(fiche.duree_mois)
        self.assertIsNone(fiche.compte_amortissement_id)
        self.assertIsNone(fiche.compte_dotation_id)

    def test_lot_invalide_est_refuse_avant_toute_ecriture(self):
        second = self._bien(
            IM_Code="LOC-002", IM_Intitule="Crédit-bail", IM_TypeImmo="1",
        )
        self.tables["18_immobilisations.csv"].append(second)
        self._ecrire_tables()
        resultat = self._importer(appliquer=True)
        self.assertFalse(resultat["import_fiches_erp_autorise"])
        self.assertEqual(Immobilisation.objects.count(), 0)
        self.assertEqual(RepriseSageImmobilisation.objects.count(), 0)

    def test_operations_comptables_bloquees_jusqua_rapprochement_ouverture(self):
        self._importer(appliquer=True)
        fiche = Immobilisation.objects.get()
        with self.assertRaisesMessage(ValidationError, "Rapprochez les soldes"):
            calculer_dotation(fiche, fiche.date_mise_en_service, fiche.date_mise_en_service)
        with self.assertRaisesMessage(ValidationError, "Rapprochez les soldes"):
            comptabiliser_dotation(fiche.pk, fiche.date_mise_en_service, fiche.date_mise_en_service)
        with self.assertRaisesMessage(ValidationError, "Rapprochez les soldes"):
            comptabiliser_ajustement_depreciation(
                fiche.pk, fiche.date_acquisition, 1000, None, None, None,
            )
        with self.assertRaisesMessage(ValidationError, "Rapprochez les soldes"):
            comptabiliser_sortie(
                fiche.pk, "CESSION", fiche.date_acquisition, None, None,
            )
        with self.assertRaisesMessage(ValidationError, "Rapprochez les soldes"):
            enregistrer_cession(
                fiche.pk, fiche.date_acquisition, fiche.date_acquisition, None, None,
            )

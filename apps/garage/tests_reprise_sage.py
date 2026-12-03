"""Contrat d'export Sage 100 Immobilisations : lecture seule et couverture du parc."""
import re
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase

from apps.garage.reprise_sage_csv import _repartir_valeur_origine


SQL_EXPORT = Path(__file__).with_name("export_sage100_immobilisations_lecture_seule.sql")


def _charger_instructions():
    source = SQL_EXPORT.read_text(encoding="utf-8")
    sans_blocs = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    sans_lignes = re.sub(r"--.*?$", "", sans_blocs, flags=re.M)
    return source, sans_lignes, [
        instruction.strip()
        for instruction in sans_lignes.split(";")
        if re.search(r"\bSELECT\b", instruction, flags=re.I)
    ]


class ExportSageImmobilisationsTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source, cls.sql, cls.instructions = _charger_instructions()

    def test_export_ne_contient_que_des_select_lecture_seule(self):
        self.assertEqual(len(self.instructions), 32)
        for instruction in self.instructions:
            self.assertRegex(instruction, r"^\s*SELECT\b")
        self.assertNotRegex(
            self.sql,
            r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE)\b",
        )
        self.assertNotRegex(self.sql, r"\bSELECT\s+\*")

    def test_export_couvre_referentiels_et_historique(self):
        tables = (
            "P_DOSSIERIMMO", "P_NATUREBIEN", "P_NATUREFISC", "P_NATUREACQ",
            "P_NATURESORTIE", "P_REGLAGES", "P_STATIMMO", "P_CATEGORIETP",
            "P_CONVEUROIMMO", "P_PREFERENCESIMMO", "P_PARAMETREIMMO",
            "F_FAMILLEIMMO", "F_FAMAMORT", "F_FAMANAL", "F_LIEU",
            "F_LIEUCONTACT", "F_IMMOBILISATION", "F_IMMONOTE",
            "F_IMMOBILISATIONMEDIA", "F_IMMOSERIE", "F_IMMOAMORT",
            "F_IMMOANAL", "F_COEFFICIENT", "F_REGLAGE", "F_DOTATION",
            "F_CESSION", "F_IMMOHISTO", "F_VIREMENTPOSTE", "F_LOYER",
            "F_ENUMSTATIMMO", "F_ENUMSTATTP",
        )
        for table in tables:
            with self.subTest(table=table):
                self.assertIn(f"FROM dbo.{table}", self.sql)

    def test_schema_reel_est_exporte_en_premier(self):
        self.assertIn("FROM INFORMATION_SCHEMA.COLUMNS", self.instructions[0])
        self.assertIn("TABLE_NAME", self.instructions[0])
        self.assertIn("ORDINAL_POSITION", self.instructions[0])

    def test_dotations_simulees_exclues_des_donnees_a_reprendre(self):
        instruction = next(
            item for item in self.instructions if "FROM dbo.F_DOTATION" in item
        )
        self.assertIn("DO_Etat <> 20", instruction)
        self.assertIn("DO_EtatOrig IS NULL OR DO_EtatOrig <> 20", instruction)
        self.assertIn("COL_LENGTH('dbo.F_DOTATION', 'DO_MajCpta')", self.sql)
        self.assertIn("COL_LENGTH('dbo.F_IMMOBILISATION', 'IM_CumulMajCptaEco')", self.sql)
        self.assertIn("COL_LENGTH('dbo.F_IMMOBILISATION', 'IM_CumulMajCptaDerog')", self.sql)
        self.assertIn("COL_LENGTH('dbo.F_IMMOHISTO', 'IH_VNC01')", self.sql)

    def test_familles_comptes_journaux_et_cinq_plans_sont_preserves(self):
        for field in (
            "FA_CodeFamille", "FA_AEImmo", "FA_Compte14", "FA_ModeAmort05",
            "FM_TypeAmo", "FM_Taux", "FN_TRepart", "FN_VRepart",
            "R_Reglage15", "JO_NumExerciceIFRS", "P_ComptaIFRS",
        ):
            with self.subTest(field=field):
                self.assertIn(field, self.sql)

    def test_identite_vehicules_series_et_documents_sont_preserves(self):
        for field in (
            "IM_Immatriculation", "IM_DatePremCircul", "IM_Genre",
            "IM_Marque", "IM_Carrosserie", "IM_CodeBarre", "IM_CodeCarte",
            "IM_NoSerie", "ME_Fichier", "IN_Note",
        ):
            with self.subTest(field=field):
                self.assertIn(field, self.sql)

    def test_historique_et_changements_de_comptes_sont_preserves(self):
        for field in (
            "IH_VNC01", "IH_VNC02", "IH_ValNouv", "IH_MajCpta", "IH_IFRS", "IH_No", "IH_DateDeb",
            "DO_MajCpta", "DO_ValDeb", "DO_Dotation", "DO_DateDeb", "DO_DateFin",
            "IM_CumulMajCptaEco", "IM_CumulMajCptaDerog",
            "VP_ImmoAnc", "VP_ImmoNouv", "VP_AmoAnc", "VP_AmoNouv",
            "RE_Cloture", "CE_Quantite", "CE_NatCess", "CE_ValCess", "CE_ValueCT", "CE_ValueLT",
            "CE_Regle", "CE_Taux", "CE_Commentaire", "CE_AmoResidu", "CE_AmoEcolFRS",
            "CE_TVA", "CE_TVAReversee", "CE_Regime", "CE_Reprise",
            "CE_Vnc", "CE_MajCpta", "CE_Cloture", "CE_AmoEco",
        ):
            with self.subTest(field=field):
                self.assertIn(field, self.sql)
        for field in (
            "CE_Quantite", "CE_Regle", "CE_Taux", "CE_Commentaire",
            "CE_AmoResidu", "CE_AmoEcolFRS", "CE_NatCess", "CE_ValCess",
            "CE_ValueCT", "CE_ValueLT", "CE_TVA", "CE_TVAReversee",
            "CE_Regime", "CE_Reprise", "CE_Cloture", "CE_MajCpta",
            "CE_Vnc", "CE_AmoEco",
        ):
            with self.subTest(cession_field=field):
                self.assertIn(f"COL_LENGTH('dbo.F_CESSION', '{field}')", self.sql)

    def test_toutes_les_colonnes_cession_lues_sont_verifiees_dans_le_schema(self):
        instruction = next(
            item for item in self.instructions if "FROM dbo.F_CESSION" in item
        )
        selection = re.search(
            r"\bSELECT\b(.*?)\bFROM\s+dbo\.F_CESSION\b",
            instruction,
            flags=re.I | re.S,
        )
        self.assertIsNotNone(selection)
        champs = sorted(set(re.findall(r"\bCE_[A-Za-z0-9_]+\b", selection.group(1))))
        self.assertGreaterEqual(len(champs), 15)
        for champ in champs:
            with self.subTest(champ=champ):
                self.assertIn(
                    f"COL_LENGTH('dbo.F_CESSION', '{champ}')",
                    self.sql,
                )

    def test_ventilation_analytique_conserve_le_nom_exact_du_champ(self):
        instruction = next(
            item for item in self.instructions if "FROM dbo.F_IMMOANAL" in item
        )
        self.assertIn("IL_indice", instruction)
        self.assertIn("IL_TRepart", instruction)
        self.assertIn("IL_VRepart", instruction)



class RepartitionValeurOrigineSageTests(SimpleTestCase):
    def test_repartition_par_compte_2_et_famille_conserve_les_totaux(self):
        resultat = _repartir_valeur_origine([
            {"IM_Code": "IMM-001", "IM_CptImmo": "245100", "FA_CodeFamille": "VEH", "IM_ValAcq": "1 200 000"},
            {"IM_Code": "IMM-002", "IM_CptImmo": "245100", "FA_CodeFamille": "VEH", "IM_ValAcq": "300000"},
            {"IM_Code": "IMM-003", "IM_CptImmo": "245200", "FA_CodeFamille": "MOB", "IM_ValAcq": "50 000"},
        ])

        self.assertEqual(resultat["total"], Decimal("1550000"))
        self.assertEqual(resultat["par_compte"]["245100"], {
            "immobilisations": 2, "valeur_origine_fcfa": "1500000",
        })
        self.assertEqual(resultat["par_compte"]["245200"], {
            "immobilisations": 1, "valeur_origine_fcfa": "50000",
        })
        self.assertEqual(resultat["par_famille"]["VEH"]["immobilisations"], 2)
        self.assertEqual(resultat["par_famille"]["MOB"]["valeur_origine_fcfa"], "50000")
        self.assertEqual(resultat["sans_compte"], 0)
        self.assertEqual(resultat["erreurs"], [])

    def test_compte_absent_et_montant_invalide_sont_signales_sans_fausser_le_total(self):
        resultat = _repartir_valeur_origine([
            {"IM_Code": "IMM-001", "IM_CptImmo": "", "FA_CodeFamille": "VEH", "IM_ValAcq": "1000"},
            {"IM_Code": "IMM-002", "IM_CptImmo": "245100", "FA_CodeFamille": "VEH", "IM_ValAcq": "inconnu"},
        ])

        self.assertEqual(resultat["total"], Decimal("1000"))
        self.assertEqual(resultat["sans_compte"], 1)
        self.assertEqual(resultat["par_compte"], {})
        self.assertEqual(resultat["erreurs"], [(3, "montant non numérique : 'inconnu'")])

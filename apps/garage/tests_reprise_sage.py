"""Contrat de sécurité du script d'export Sage Immobilisations (lecture seule)."""
import re
from pathlib import Path

from django.test import SimpleTestCase


SCRIPT = Path(__file__).with_name("export_sage100_immobilisations_lecture_seule.sql")


class ExportSageImmobilisationsTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sql = SCRIPT.read_text(encoding="utf-8")

    def test_export_ne_contient_que_des_select(self):
        sans_commentaires = re.sub(r"/\*.*?\*/|--[^\n]*", "", self.sql, flags=re.S)
        instructions = [part.strip() for part in sans_commentaires.split(";") if part.strip()]

        self.assertEqual(len(instructions), 8)
        for instruction in instructions:
            self.assertRegex(instruction, r"(?is)^SELECT\b")
        self.assertNotRegex(
            sans_commentaires,
            r"(?i)\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|CREATE|EXEC(?:UTE)?)\b",
        )

    def test_export_couvre_le_cycle_de_vie_du_parc(self):
        for table in (
            "F_LIEU",
            "F_IMMOBILISATION",
            "F_IMMOAMORT",
            "F_IMMOANAL",
            "F_DOTATION",
            "F_CESSION",
            "F_IMMOHISTO",
        ):
            with self.subTest(table=table):
                self.assertIn(f"FROM dbo.{table}", self.sql)

    def test_dotations_simulees_exclues_et_plans_distincts_conserves(self):
        self.assertIn("DO_TypeAmo", self.sql)
        self.assertRegex(self.sql, r"(?i)WHERE\s+DO_Etat\s*<>\s*20")
        self.assertIn("ORDER BY IM_Code, DO_TypeAmo", self.sql)

    def test_export_preserve_les_valeurs_et_liens_necessaires_au_rapprochement(self):
        for champ in (
            "IM_Code",
            "IM_ValAcq",
            "IM_DateAcq",
            "IM_DateServ",
            "IM_CptImmo",
            "IM_DotEco",
            "DO_Dotation",
            "CE_Vnc",
            "IH_VNC01",
            "LI_Intitule",
            "CA_Num",
            "IL_indice",
        ):
            with self.subTest(champ=champ):
                self.assertIn(champ, self.sql)

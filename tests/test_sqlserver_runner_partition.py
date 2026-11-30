"""Tests unitaires de l'affectation des classes au runner SQL Server."""
import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

RACINE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "sqlserver_test_runner", RACINE / "tests_navigateur" / "sqlserver_test_runner.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
shard_for_class = MODULE.shard_for_class


class SqlServerPartitionTests(unittest.TestCase):
    def test_classes_lentes_deplacees_vers_le_shard_le_moins_charge(self):
        attendus = {
            "apps.transport.tests.SimulationPlusieursMoisTests": 0,
            "apps.transport.tests.SimulationLongueTransactionTests": 1,
            "apps.core.tests_dossiers_parcours.DossierGenereReelTests": 0,
            "apps.core.tests_reprise_sage_complete.EcranRepriseTests": 0,
            "apps.core.tests_base_donnees.BaseSQLiteTests": 1,
            "apps.core.tests_base_donnees.BaseSQLServerTests": 0,
            "apps.core.tests_administration_onglets.AdministrationOngletsTests": 1,
            "apps.echanges.tests.ScenarioTroisDossiersTests": 0,
            "apps.echanges.tests_synchro.SynchronisationRelaisInternetTests": 1,
            "apps.echanges.tests_imprevus_voyage.ImprevusTroisDossiersTests": 1,
        }
        for classe, shard in attendus.items():
            with self.subTest(classe=classe):
                self.assertEqual(shard_for_class(classe, 2), shard)

    def test_une_classe_est_affectee_a_un_seul_shard(self):
        classes = [
            "apps.transport.tests.SimulationPlusieursMoisTests",
            "apps.transport.tests.SimulationLongueTransactionTests",
            "apps.core.tests_dossiers_parcours.DossierGenereReelTests",
            "apps.core.tests_reprise_sage_complete.EcranRepriseTests",
            "apps.core.tests_base_donnees.BaseSQLiteTests",
            "apps.core.tests_base_donnees.BaseSQLServerTests",
            "apps.core.tests_administration_onglets.AdministrationOngletsTests",
            "apps.echanges.tests.ScenarioTroisDossiersTests",
            "apps.echanges.tests_synchro.SynchronisationRelaisInternetTests",
            "apps.echanges.tests_imprevus_voyage.ImprevusTroisDossiersTests",
            "apps.core.tests_reprise_sage.RepriseSageTests",
            "apps.transport.tests.PlanAnalytiqueCompletTests",
        ]
        for classe in classes:
            affectations = [shard_for_class(classe, 2) == n for n in (0, 1)]
            self.assertEqual(sum(affectations), 1, classe)

    def test_hachage_reste_stable_pour_les_autres_matrices(self):
        classe = "apps.transport.tests.ReportingSurLesEtatsTests"
        self.assertEqual(shard_for_class(classe, 2), shard_for_class(classe, 2))
        self.assertEqual(shard_for_class(classe, 1), 0)
        self.assertEqual(shard_for_class(classe, 3), int.from_bytes(
            __import__("hashlib").sha256(classe.encode()).digest()[:8], "big"
        ) % 3)

    def test_nombre_de_shards_invalide_refuse(self):
        with self.assertRaises(ValueError):
            shard_for_class("apps.core.tests.Exemple", 0)


    def test_profil_sql_est_emis_par_la_suite_de_sa_classe(self):
        classe = "apps.transport.tests.SimulationLongueTransactionTests"
        self.assertEqual(shard_for_class(classe, 2), 1)
        workflow = (RACINE / ".github" / "workflows" / "controle.yml").read_text(
            encoding="utf-8"
        )
        debut = workflow.index("      - name: Tests (SQL Server 2022)")
        fin = workflow.index("      - name: Diagnostic SQL Server apres echec", debut)
        bloc = workflow[debut:fin]
        self.assertIn("[SIM-SQL-ETAPE]", bloc)
        self.assertIn("[SIM-SQL-SIGNATURE]", bloc)
        self.assertIn("16m python -u tests_navigateur/sqlserver_test_runner.py", bloc)
        self.assertNotIn("Profil SQL ciblé — simulation multi-mois", workflow)
        self.assertNotIn("_PROFILE", workflow)
        self.assertEqual(
            MODULE.TEST_PROFILE_SQL_SIMULATION,
            classe + ".test_jusqu_a_une_date_le_dernier_mois_s_arrete_a_ce_jour",
        )

    def test_profil_sql_exhaustif_est_limite_au_test_long_et_restaure_env(self):
        variable = "SIMULATION_SQL_DIAGNOSTIC"
        with patch.dict(os.environ, {variable: "0"}, clear=True):
            with MODULE.profil_sql_simulation_pour_test(MODULE.TEST_PROFILE_SQL_SIMULATION):
                self.assertEqual(os.environ.get(variable), "1")
            self.assertEqual(os.environ.get(variable), "0")

            with MODULE.profil_sql_simulation_pour_test(
                "apps.transport.tests.TransportTests.test_autre"
            ):
                self.assertNotIn(variable, os.environ)
            self.assertEqual(os.environ.get(variable), "0")


class SqlServerMetricsTests(unittest.TestCase):
    def test_agregation_compte_durees_maximum_erreurs_et_imbrication(self):
        mesures = {}
        MODULE._enregistrer_mesure(mesures, "atomic_scope", 1.25)
        MODULE._enregistrer_mesure(mesures, "atomic_scope", 0.50, failed=True, nested=True)
        self.assertEqual(mesures["atomic_scope"]["count"], 2)
        self.assertAlmostEqual(mesures["atomic_scope"]["total"], 1.75)
        self.assertAlmostEqual(mesures["atomic_scope"]["max"], 1.25)
        self.assertEqual(mesures["atomic_scope"]["errors"], 1)
        self.assertEqual(mesures["atomic_scope"]["nested"], 1)
        self.assertEqual(mesures["atomic_scope"]["exceptions"], 0)

    def test_alias_none_et_alias_de_creation_sont_normalises(self):
        class AtomicSansAlias:
            using = None

        class ConnexionSqlServer:
            alias = "sqlserver"

        class CreationBase:
            connection = ConnexionSqlServer()

        self.assertEqual(MODULE._alias_pour_base(AtomicSansAlias()), "default")
        self.assertEqual(MODULE._alias_pour_base(CreationBase()), "sqlserver")

    def test_wrapper_preserve_le_retour_et_mesure_la_methode(self):
        evenements = []

        class Connexion:
            alias = "default"

        def enregistrer(receiver, operation, elapsed, failed=False, nested=False):
            evenements.append((receiver.alias, operation, elapsed, failed, nested))

        def originale(self, valeur):
            return valeur + 1

        mesuree = MODULE._emballer_methode(originale, "commit", enregistrer)
        self.assertEqual(mesuree(Connexion(), 41), 42)
        self.assertEqual(len(evenements), 1)
        self.assertEqual(evenements[0][:2], ("default", "commit"))
        self.assertGreaterEqual(evenements[0][2], 0)
        self.assertFalse(evenements[0][3])

    def test_wrapper_compte_les_erreurs_sans_les_masquer(self):
        evenements = []

        class Connexion:
            alias = "sqlserver"

        def enregistrer(receiver, operation, elapsed, failed=False, nested=False):
            evenements.append((receiver.alias, operation, failed))

        def originale(self):
            raise RuntimeError("échec de connexion simulé")

        mesuree = MODULE._emballer_methode(originale, "rollback", enregistrer)
        with self.assertRaisesRegex(RuntimeError, "simulé"):
            mesuree(Connexion())
        self.assertEqual(evenements, [("sqlserver", "rollback", True)])

    def test_lifecycle_base_est_mesure_comme_une_operation(self):
        evenements = []

        class Creation:
            alias = "default"

        def enregistrer(receiver, operation, elapsed, failed=False, nested=False):
            evenements.append((receiver.alias, operation, failed))

        def originale(self, keepdb=False):
            return "test_erp"

        mesuree = MODULE._emballer_methode(originale, "create_test_db", enregistrer)
        self.assertEqual(mesuree(Creation(), keepdb=True), "test_erp")
        self.assertEqual(evenements, [("default", "create_test_db", False)])

    def test_alias_cursor_wrapper_utilise_la_connexion_db(self):
        class ConnexionSqlServer:
            alias = "sqlserver"

        class Curseur:
            db = ConnexionSqlServer()

        self.assertEqual(MODULE._alias_pour_base(Curseur()), "sqlserver")

    def test_wrapper_cursor_preserve_resultat_et_params(self):
        evenements = []

        class Curseur:
            db = type("Connexion", (), {"alias": "default"})()

        def enregistrer(receiver, operation, elapsed, failed=False, nested=False):
            evenements.append((receiver.db.alias, operation, failed))

        def execute(self, sql, params=None):
            return len(sql) + len(params or ())

        mesuree = MODULE._emballer_methode(execute, "cursor_execute", enregistrer)
        self.assertEqual(mesuree(Curseur(), "SELECT ?", [1]), 9)
        self.assertEqual(evenements, [("default", "cursor_execute", False)])




    def test_contexte_exceptionnel_ne_compte_pas_comme_erreur_de_methode_sql(self):
        mesures = {}
        MODULE._enregistrer_mesure(
            mesures, "atomic_exit", 0.002, failed=False, exceptional=True
        )
        self.assertEqual(mesures["atomic_exit"]["errors"], 0)
        self.assertEqual(mesures["atomic_exit"]["exceptions"], 1)

    def test_duree_transaction_classe_distincte_de_setUpClass(self):
        alias, par_test = {}, {}
        MODULE._enregistrer_mesure_par_test(
            alias, par_test, "default", "transaction_classe ExempleTests",
            "atomic_scope", 186.461, failed=False, nested=False,
        )
        self.assertIn(("transaction_classe ExempleTests", "default"), par_test)
        self.assertNotIn(("tearDownClass ExempleTests", "default"), par_test)
        self.assertNotIn(("setUpClass ExempleTests", "default"), par_test)
        self.assertEqual(
            par_test[("transaction_classe ExempleTests", "default")]["atomic_scope"]["max"],
            186.461,
        )

    def test_atomic_scope_transmet_explicitement_le_proprietaire(self):
        evenements = []

        def enregistrer(receiver, operation, elapsed, failed=False, nested=False,
                        test_name_override=None, exceptional=False):
            evenements.append((operation, test_name_override, elapsed, nested, exceptional))

        transaction = {
            "id": 1, "alias": "default", "started": 0.0,
            "nested": True, "test_name": "setUpClass ExempleTests",
        }
        MODULE._enregistrer_atomic_scope(
            enregistrer, object(), transaction, 2.5, failed=False, exceptional=True
        )
        self.assertEqual(evenements, [
            ("atomic_scope", "transaction_classe ExempleTests", 2.5, True, True)
        ])



class SqlServerDropBatchTests(unittest.TestCase):
    def _creation(self, azure=False):
        appels = []

        class Curseur:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def execute(self, sql):
                appels.append(sql)

        class Operations:
            @staticmethod
            def quote_name(name):
                return f"[{name}]"

        class Connexion:
            to_azure_sql_db = azure
            ops = Operations()

        class Creation:
            connection = Connexion()

            def cursor(self):
                return Curseur()

            def _destroy_test_db(self, test_database_name, verbosity):
                raise AssertionError("La méthode originale ne doit plus être appelée")

        return Creation, appels

    def test_alter_et_drop_sont_envoyes_dans_un_seul_batch(self):
        Creation, appels = self._creation()
        self.assertTrue(MODULE.patch_sqlserver_drop_batch(Creation))
        Creation()._destroy_test_db("test_ERP_ESSAI", 0)
        self.assertEqual(len(appels), 1)
        self.assertEqual(
            appels[0],
            "ALTER DATABASE [test_ERP_ESSAI] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
            "DROP DATABASE [test_ERP_ESSAI]",
        )

    def test_azure_sql_conserve_le_drop_seul(self):
        Creation, appels = self._creation(azure=True)
        self.assertTrue(MODULE.patch_sqlserver_drop_batch(Creation))
        Creation()._destroy_test_db("test_ERP_ESSAI", 0)
        self.assertEqual(appels, ["DROP DATABASE [test_ERP_ESSAI]"])


if __name__ == "__main__":
    unittest.main()

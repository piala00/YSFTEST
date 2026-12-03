"""Tests unitaires de la répartition des classes SQL Server par durée mesurée."""
import unittest

from tests_navigateur.sqlserver_test_runner import shard_for_class


class SqlServerShardAssignmentTests(unittest.TestCase):
    def test_migration_sqlserver_lourde_est_deplacee_vers_shard_0(self):
        self.assertEqual(
            shard_for_class("apps.core.tests_base_donnees.BaseSQLServerTests", 2),
            0,
        )

    def test_simulations_et_dossiers_generes_restent_sur_shard_0(self):
        classes = (
            "apps.transport.tests.SimulationPlusieursMoisTests",
            "apps.transport.tests.SimulationLongueTransactionTests",
            "apps.core.tests_base_donnees.BaseSQLiteTests",
        )
        for class_name in classes:
            with self.subTest(class_name=class_name):
                self.assertEqual(shard_for_class(class_name, 2), 0)

    def test_dossiers_multi_agences_et_synchronisation_restent_sur_shard_1(self):
        classes = (
            "apps.core.tests_dossiers_parcours.DossierGenereReelTests",
            "apps.echanges.tests.ScenarioTroisDossiersTests",
            "apps.echanges.tests_synchro.SynchronisationRelaisInternetTests",
            "apps.echanges.tests_imprevus_voyage.ImprevusTroisDossiersTests",
        )
        for class_name in classes:
            with self.subTest(class_name=class_name):
                self.assertEqual(shard_for_class(class_name, 2), 1)

    def test_un_seul_shard_conserve_toutes_les_classes(self):
        self.assertEqual(
            shard_for_class("apps.core.tests_base_donnees.BaseSQLServerTests", 1),
            0,
        )


if __name__ == "__main__":
    unittest.main()

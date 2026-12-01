from django.test import SimpleTestCase

from apps.core.management.commands.recenser_boutons_commercial import generer


class RecensementBoutonsCommercialTests(SimpleTestCase):
    def test_recensement_statique_ne_requiert_aucune_base(self):
        # SimpleTestCase interdit les requêtes SQL : cette commande doit rester
        # exécutable dans le workflow statique sans migrate ni init_erp.
        lignes, bilan = generer()
        self.assertGreater(bilan["menu_commandes"], 0)
        self.assertGreater(bilan["menu_conteneurs"], 0)
        self.assertTrue(any(ligne["libelle"] == "Documents des ventes" for ligne in lignes))
        self.assertFalse(any(ligne["libelle"] == "Activité des chauffeurs" for ligne in lignes))
        self.assertTrue(all(ligne["famille"] in ("menu_commande", "menu_conteneur", "controle_html")
                            for ligne in lignes))

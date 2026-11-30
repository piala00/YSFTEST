from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comptabilite.models import Journal
from apps.comptabilite.services import constater_variation_stock, soldes_par_compte
from apps.core.models import Societe

from .models import Article, Depot, Document, Inventaire, LigneDocument, Reglement, StockDepot, Tiers


class BaseCommerciale(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", verbosity=0, regime_tva="automatique")   # ces calculs supposent la TVA activée
        cls.client_ = Tiers.objects.create(code="C1", nom="Client test")
        cls.fournisseur = Tiers.objects.create(code="F1", nom="Fournisseur test", type_tiers=Tiers.FOURNISSEUR)
        cls.article = Article.objects.create(reference="A1", designation="Article", prix_achat=800, prix_vente=1000)
        cls.depot = Depot.par_defaut()
        cls.agence = Depot.objects.create(code="AG", intitule="Agence")

    def setUp(self):
        # 100 unités à 800 dans le dépôt principal
        self.document(Document.STOCK_ENTREE, None, quantite=100, prix=800).valider()
        self.article.refresh_from_db()

    def document(self, type_document, tiers, quantite=10, prix=1000, **champs):
        doc = Document.objects.create(type_document=type_document, tiers=tiers, **champs)
        LigneDocument.objects.create(document=doc, article=self.article, quantite=quantite, prix_unitaire=prix)
        doc.recalculer()
        return doc

    def stock(self, depot=None):
        self.article.refresh_from_db()
        return StockDepot.quantite_de(self.article.pk, (depot or self.depot).pk) if depot else self.article.stock


class DocumentsVentesAchatsTests(BaseCommerciale):
    def test_calcul_ligne_tva_19_25(self):
        doc = self.document(Document.FACTURE, self.client_, quantite=3, prix=1000)
        self.assertEqual(doc.total_ht, Decimal("3000"))
        self.assertEqual(doc.total_tva, Decimal("578"))  # 577,5 arrondi
        self.assertEqual(doc.total_ttc, Decimal("3578"))

    def test_validation_facture_numerote_comptabilise_et_destocke(self):
        doc = self.document(Document.FACTURE, self.client_).valider()
        self.assertTrue(doc.numero.startswith("FA"))
        self.assertTrue(doc.ecriture.equilibree)
        soldes = soldes_par_compte(doc.date)
        self.assertEqual(soldes["4111000"], Decimal("11925"))
        self.assertEqual(soldes["7010000"], Decimal("-10000"))
        self.assertEqual(soldes["4431000"], Decimal("-1925"))
        self.assertEqual(self.stock(), Decimal("90"))
        self.assertEqual(self.stock(self.depot), Decimal("90"))

    def test_facture_fournisseur(self):
        doc = self.document(Document.ACHAT_FACTURE, self.fournisseur, prix=800).valider()
        soldes = soldes_par_compte(doc.date)
        self.assertEqual(soldes["6010000"], Decimal("8000"))
        self.assertEqual(soldes["4452000"], Decimal("1540"))
        self.assertEqual(soldes["4011000"], Decimal("-9540"))
        self.assertEqual(self.stock(), Decimal("110"))

    def test_chaine_devis_commande_livraison_facture(self):
        devis = self.document(Document.DEVIS, self.client_).valider()
        self.assertIsNone(devis.ecriture)
        commande = devis.transformer(Document.COMMANDE)
        commande.valider()
        devis.refresh_from_db()
        self.assertEqual(devis.statut, Document.TRANSFORME)
        bl = commande.transformer(Document.LIVRAISON)
        bl.valider()
        facture = bl.facture_auto                     # le magasin a livré : facture établie et validée le jour même
        self.assertEqual((facture.statut, facture.date), (Document.VALIDE, bl.date))
        # Le stock n'est mouvementé qu'une fois (par le BL)
        self.assertEqual(self.stock(), Decimal("90"))
        self.assertIsNotNone(facture.ecriture)

    def test_livraison_partielle_et_reliquat(self):
        commande = self.document(Document.COMMANDE, self.client_, quantite=10).valider()
        bl = commande.transformer(Document.LIVRAISON)
        ligne = bl.lignes.get()
        ligne.quantite = 6
        ligne.save()
        bl.valider()
        commande.refresh_from_db()
        self.assertEqual(commande.statut, Document.VALIDE)
        self.assertTrue(commande.partiellement_transforme)
        self.assertEqual(commande.lignes.get().reste_a_transformer, Decimal("4"))
        # Le second BL reprend uniquement le reliquat
        bl2 = commande.transformer(Document.LIVRAISON)
        self.assertEqual(bl2.lignes.get().quantite, Decimal("4"))
        bl2.valider()
        commande.refresh_from_db()
        self.assertEqual(commande.statut, Document.TRANSFORME)
        with self.assertRaises(ValidationError):
            commande.transformer(Document.LIVRAISON)
        self.assertEqual(self.stock(), Decimal("90"))

    def test_annulation_bl_remet_le_stock_et_le_reliquat(self):
        Societe.objects.update(facturation_auto_livraison=Societe.FACTURATION_AUCUNE)   # BL non encore facturé
        commande = self.document(Document.COMMANDE, self.client_, quantite=10).valider()
        bl = commande.transformer(Document.LIVRAISON)
        bl.valider()
        self.assertEqual(self.stock(), Decimal("90"))
        bl.annuler()
        commande.refresh_from_db()
        self.assertEqual(self.stock(), Decimal("100"))
        self.assertEqual(commande.statut, Document.VALIDE)
        self.assertEqual(commande.lignes.get().reste_a_transformer, Decimal("10"))

    def test_transformation_interdite(self):
        devis = self.document(Document.DEVIS, self.client_).valider()
        with self.assertRaises(ValidationError):
            devis.transformer(Document.AVOIR)

    def test_tiers_incompatible(self):
        doc = Document(type_document=Document.FACTURE, tiers=self.fournisseur)
        with self.assertRaises(ValidationError):
            doc.clean()

    def test_reglement_impute_et_comptabilise(self):
        f1 = self.document(Document.FACTURE, self.client_).valider()
        f2 = self.document(Document.FACTURE, self.client_).valider()
        caisse = Journal.objects.get(code="CA")
        with self.assertRaises(ValidationError):                       # reçu de créance sans facture : refusé
            Reglement(tiers=self.client_, journal=caisse, montant=Decimal("15000")).enregistrer()
        # Un versement de 15 000 pour deux factures : un seul reçu, réglant f1 en totalité et f2 en partie
        reglement = Reglement(tiers=self.client_, journal=caisse, montant=Decimal("15000")).enregistrer([f2, f1])
        self.assertEqual([(i.document, i.montant) for i in reglement.imputations.order_by("id")],
                         [(f1, Decimal("11925")), (f2, Decimal("3075"))])          # la plus ancienne d'abord
        self.assertEqual(reglement.en_attente_de_rattachement, 0)
        f1.refresh_from_db(); f2.refresh_from_db()
        self.assertEqual(f1.reste_a_payer, 0)
        self.assertEqual(f2.reste_a_payer, Decimal("11925") * 2 - Decimal("15000"))
        soldes = soldes_par_compte(reglement.date)
        self.assertEqual(soldes["5711000"], Decimal("15000"))
        self.assertEqual(self.client_.solde_comptable(), Decimal("11925") * 2 - Decimal("15000"))

    def test_reste_du_recu_en_attente_puis_rattache(self):
        f1 = self.document(Document.FACTURE, self.client_).valider()               # 11 925
        caisse = Journal.objects.get(code="CA")
        recu = Reglement(tiers=self.client_, journal=caisse, montant=Decimal("20000"), facture=f1).enregistrer()
        f1.refresh_from_db()
        self.assertEqual((f1.reste_a_payer, recu.en_attente_de_rattachement), (0, Decimal("8075")))
        self.assertEqual(self.client_.recus_en_attente(), [recu])
        self.assertEqual(self.client_.solde_comptable(), Decimal("-8075"))       # avance du client en comptabilité
        f2 = self.document(Document.FACTURE, self.client_).valider()
        with self.assertRaises(ValidationError):                                   # pas plus que le reste du reçu
            recu.rattacher(f2, Decimal("9000"))
        recu.rattacher(f2)
        f2.refresh_from_db()
        self.assertEqual((f2.reste_a_payer, recu.en_attente_de_rattachement), (Decimal("3850"), 0))
        self.assertEqual(self.client_.recus_en_attente(), [])
        with self.assertRaisesMessage(ValidationError, "plus de reste"):
            recu.rattacher(f2)

    def test_formulaire_recu_plusieurs_factures_et_rattachement(self):
        from django.contrib.auth import get_user_model

        self.client.force_login(get_user_model().objects.create_superuser("caisse", "", "x"))
        f1 = self.document(Document.FACTURE, self.client_).valider()
        f2 = self.document(Document.FACTURE, self.client_).valider()
        caisse = Journal.objects.get(code="CA")
        page = self.client.get(reverse("commercial:reglement_create") + f"?document={f1.pk}")
        self.assertContains(page, f2.numero)                                       # autres factures du client proposées
        reponse = self.client.post(reverse("commercial:reglement_create"), {
            "tiers": self.client_.pk, "factures": [f1.pk, f2.pk], "date": f1.date.isoformat(), "mode": "ESPECES",
            "journal": caisse.pk, "montant": "30000", "libelle": "Versement"})
        recu = Reglement.objects.get(libelle="Versement")
        self.assertRedirects(reponse, reverse("commercial:reglement_create") + f"?tiers={self.client_.pk}&filtre=")  # reste dans la saisie
        saisie = self.client.get(reverse("commercial:reglement_create") + f"?tiers={self.client_.pk}")
        self.assertContains(saisie, recu.numero)                                   # liste des règlements du client
        self.assertContains(saisie, "Total imputé")
        self.assertNotContains(saisie, f'value="{f1.pk}"')                          # f1 soldée : plus proposée
        self.assertEqual((recu.imputations.count(), recu.en_attente_de_rattachement), (2, Decimal("30000") - 2 * Decimal("11925")))
        self.assertContains(self.client.get(reverse("commercial:reglement_detail", args=[recu.pk])), "Rattacher à une facture")
        f3 = self.document(Document.FACTURE, self.client_).valider()
        self.assertContains(self.client.get(reverse("commercial:document_detail", args=[f3.pk])), "en attente de rattachement")
        self.client.post(reverse("commercial:reglement_rattacher", args=[recu.pk]), {"facture": f3.pk})
        f3.refresh_from_db()
        self.assertEqual((f3.reste_a_payer, recu.en_attente_de_rattachement), (Decimal("11925") - Decimal("6150"), 0))
        self.assertEqual(recu.imputations.get(document=f3).cree_par.username, "caisse")   # qui a rattaché

    def test_reglement_en_attente_de_facture(self):
        caisse = Journal.objects.get(code="CA")
        with self.assertRaisesMessage(ValidationError, "en attente de facture"):     # ni facture ni choix explicite
            Reglement(tiers=self.client_, journal=caisse, montant=Decimal("5000")).enregistrer()
        recu = Reglement(tiers=self.client_, journal=caisse, montant=Decimal("5000")).enregistrer(en_attente=True)
        self.assertEqual((recu.imputations.count(), recu.en_attente_de_rattachement), (0, Decimal("5000")))
        f = self.document(Document.FACTURE, self.client_).valider()
        recu.rattacher(f)
        f.refresh_from_db()
        self.assertEqual(f.reste_a_payer, Decimal("11925") - Decimal("5000"))

    def test_montants_imputes_saisis_par_facture(self):
        f1 = self.document(Document.FACTURE, self.client_).valider()
        f2 = self.document(Document.FACTURE, self.client_).valider()
        caisse = Journal.objects.get(code="CA")
        recu = Reglement(tiers=self.client_, journal=caisse, montant=Decimal("10000")).enregistrer(
            [f1, f2], montants={f1.pk: "3000", f2.pk: "5000"})
        self.assertEqual({i.document_id: i.montant for i in recu.imputations.all()}, {f1.pk: 3000, f2.pk: 5000})
        self.assertEqual(recu.en_attente_de_rattachement, Decimal("2000"))
        with self.assertRaises(ValidationError):                                    # plus que le montant du règlement
            Reglement(tiers=self.client_, journal=caisse, montant=Decimal("1000")).enregistrer([f2], montants={f2.pk: "2000"})

    def test_reglement_partiel_et_facture_d_un_autre_client(self):
        f = self.document(Document.FACTURE, self.client_).valider()
        caisse = Journal.objects.get(code="CA")
        autre = Tiers.objects.create(code="CAUTRE", nom="Autre client")
        with self.assertRaisesMessage(ValidationError, "n'est pas celle de"):          # facture d'un autre client
            Reglement(tiers=autre, journal=caisse, montant=Decimal("100"), facture=f).enregistrer()
        Reglement(tiers=self.client_, journal=caisse, montant=Decimal("10000"), facture=f).enregistrer()
        Reglement(tiers=self.client_, journal=caisse, montant=f.total_ttc - Decimal("10000"), facture=f).enregistrer()
        f.refresh_from_db()
        self.assertEqual((f.reste_a_payer, f.recus.count()), (0, 2))                  # deux reçus, facture soldée
        with self.assertRaises(ValidationError):                                       # facture déjà soldée
            Reglement(tiers=self.client_, journal=caisse, montant=Decimal("1"), facture=f).enregistrer()

    def test_facture_de_retour_remet_le_stock(self):
        facture = self.document(Document.FACTURE, self.client_).valider()
        retour = facture.transformer(Document.FACTURE_RETOUR)
        retour.valider()
        self.assertEqual(self.client_.solde_comptable(), 0)
        self.assertEqual(self.stock(), Decimal("100"))

    def test_facture_d_avoir_financiere_ne_touche_pas_le_stock(self):
        facture = self.document(Document.FACTURE, self.client_).valider()
        avoir = facture.transformer(Document.AVOIR)
        avoir.valider()
        self.assertEqual(self.client_.solde_comptable(), 0)
        self.assertEqual(self.stock(), Decimal("90"))

    def test_bon_de_retour_puis_facture_de_retour(self):
        bl = self.document(Document.LIVRAISON, self.client_).valider()
        retour = bl.transformer(Document.RETOUR)
        retour.valider()
        self.assertEqual(self.stock(), Decimal("100"))
        facture_retour = retour.transformer(Document.FACTURE_RETOUR)
        facture_retour.valider()
        self.assertEqual(self.stock(), Decimal("100"))   # pas de second mouvement
        self.assertEqual(self.client_.solde_comptable(), Decimal("-11925"))

    def test_facture_validee_non_annulable(self):
        facture = self.document(Document.FACTURE, self.client_).valider()
        with self.assertRaises(ValidationError):
            facture.annuler()


class StocksTests(BaseCommerciale):
    def test_cmup_recalcule_aux_entrees(self):
        self.assertEqual(self.article.cmup, Decimal("800"))
        self.document(Document.ACHAT_RECEPTION, self.fournisseur, quantite=100, prix=1000).valider()
        self.article.refresh_from_db()
        self.assertEqual(self.article.cmup, Decimal("900"))          # (100×800 + 100×1000) / 200
        self.assertEqual(self.article.valeur_stock, Decimal("180000"))
        # Une sortie ne modifie pas le CMUP
        self.document(Document.LIVRAISON, self.client_, quantite=50).valider()
        self.article.refresh_from_db()
        self.assertEqual(self.article.cmup, Decimal("900"))

    def test_stock_negatif_refuse(self):
        with self.assertRaises(ValidationError):
            self.document(Document.LIVRAISON, self.client_, quantite=150).valider()
        self.assertEqual(self.stock(), Decimal("100"))
        societe = Societe.get()
        societe.stock_negatif_autorise = True
        societe.save()
        self.document(Document.LIVRAISON, self.client_, quantite=150).valider()
        self.assertEqual(self.stock(), Decimal("-50"))

    def test_stock_controle_par_depot(self):
        with self.assertRaises(ValidationError):
            self.document(Document.LIVRAISON, self.client_, quantite=5, depot=self.agence).valider()

    def test_mouvement_de_transfert(self):
        self.document(Document.STOCK_VIREMENT, None, quantite=30, depot=self.depot, depot_destination=self.agence).valider()
        self.assertEqual(self.stock(self.depot), Decimal("70"))
        self.assertEqual(self.stock(self.agence), Decimal("30"))
        self.assertEqual(self.stock(), Decimal("100"))
        self.document(Document.LIVRAISON, self.client_, quantite=5, depot=self.agence).valider()
        self.assertEqual(self.stock(self.agence), Decimal("25"))

    def test_transfert_vers_le_meme_depot_refuse(self):
        doc = self.document(Document.STOCK_VIREMENT, None, depot=self.depot, depot_destination=self.depot)
        with self.assertRaises(ValidationError):
            doc.valider()

    def test_mouvement_de_sortie_sans_ecriture(self):
        doc = self.document(Document.STOCK_SORTIE, None, quantite=10, prix=0).valider()
        self.assertIsNone(doc.ecriture)
        self.assertEqual(doc.total_ht, Decimal("8000"))     # valorisé au CMUP
        self.assertEqual(self.stock(), Decimal("90"))

    def test_saisie_inventaire_genere_les_ecarts(self):
        inventaire = Inventaire.objects.create(depot=self.depot)
        inventaire.initialiser_lignes()
        ligne = inventaire.lignes.get(article=self.article)
        self.assertEqual(ligne.stock_theorique, Decimal("100"))
        ligne.stock_reel = Decimal("97")
        ligne.save()
        inventaire.valider()
        self.assertEqual(self.stock(), Decimal("97"))
        self.assertIsNotNone(inventaire.mouvement_sortie)
        self.assertIsNone(inventaire.mouvement_entree)
        self.assertEqual(inventaire.mouvement_sortie.type_document, Document.STOCK_SORTIE)
        with self.assertRaises(ValidationError):
            inventaire.valider()

    def test_variation_stock_comptabilisee_au_cmup(self):
        constater_variation_stock(timezone.localdate())
        soldes = soldes_par_compte(timezone.localdate())
        self.assertEqual(soldes["3110000"], Decimal("80000"))   # 100 × 800
        self.assertEqual(soldes["6031000"], Decimal("-80000"))
        with self.assertRaises(ValidationError):
            constater_variation_stock(timezone.localdate())


class RecetteBoutonsDocumentsTests(TestCase):
    def test_refuse_une_base_qui_n_est_pas_de_recette(self):
        from django.core.management.base import CommandError

        with self.assertRaisesMessage(CommandError, "Base de recette seulement"):
            call_command("recette_boutons_documents", sortie="/tmp/inutile")


class BaremesRemisesTests(BaseCommerciale):
    """Barèmes (façon Sage) : remise automatique la plus précise, promotion datée, remise manuelle prioritaire."""

    def ligne_remise(self, quantite=10, remise=0):
        doc = Document.objects.create(type_document=Document.FACTURE, tiers=self.client_)
        l = LigneDocument.objects.create(document=doc, article=self.article, quantite=quantite,
                                         prix_unitaire=1000, remise=remise)
        l.refresh_from_db()
        return l

    def test_remise_automatique_la_plus_precise(self):
        from .models import Bareme

        Bareme.objects.create(type_bareme="REMISE", sens="CLIENT", libelle="Tous clients", taux=5)
        l = self.ligne_remise()
        self.assertEqual(l.remise, 5)                                  # barème général appliqué
        self.assertEqual(l.montant_ht, 10 * 1000 * Decimal("0.95"))
        self.assertIsNotNone(l.remise_bareme_id)
        # un barème plus précis (cet article) l'emporte
        Bareme.objects.create(type_bareme="REMISE", sens="CLIENT", libelle="Cet article", article=self.article, taux=8)
        self.assertEqual(self.ligne_remise().remise, 8)

    def test_escalier_quantite(self):
        from .models import Bareme

        Bareme.objects.create(type_bareme="REMISE", sens="CLIENT", libelle="Gros volume", quantite_min=50, taux=12)
        self.assertEqual(self.ligne_remise(quantite=10).remise, 0)     # sous le seuil : pas de remise
        self.assertEqual(self.ligne_remise(quantite=60).remise, 12)    # au-dessus : remise accordée

    def test_remise_manuelle_prioritaire(self):
        from .models import Bareme

        Bareme.objects.create(type_bareme="REMISE", sens="CLIENT", libelle="Général", taux=5)
        l = self.ligne_remise(remise=15)
        self.assertEqual(l.remise, 15)                                 # remise saisie conservée
        self.assertIsNone(l.remise_bareme_id)

    def test_promotion_datee(self):
        import datetime

        from .models import Bareme

        Bareme.objects.create(type_bareme="PROMOTION", sens="CLIENT", libelle="Soldes janvier", taux=20,
                              debut=datetime.date(2000, 1, 1), fin=datetime.date(2000, 1, 31))
        self.assertEqual(self.ligne_remise().remise, 0)                # hors période : pas de promotion
        doc = Document.objects.create(type_document=Document.FACTURE, tiers=self.client_, date=datetime.date(2000, 1, 15))
        l = LigneDocument.objects.create(document=doc, article=self.article, quantite=10, prix_unitaire=1000)
        self.assertEqual(l.remise, 20)                                 # dans la période : promotion appliquée

    def test_ecran_baremes(self):
        from django.contrib.auth import get_user_model

        self.client.force_login(get_user_model().objects.create_superuser("chef", "", "Chef-ok-2026"))
        self.assertEqual(self.client.get(reverse("commercial:baremes") + "?type=REMISE&sens=CLIENT").status_code, 200)
        reponse = self.client.post(reverse("commercial:bareme_create"),
                                   {"type_bareme": "REMISE", "sens": "CLIENT", "libelle": "T", "quantite_min": "0",
                                    "taux": "5", "actif": "on"})
        self.assertEqual(reponse.status_code, 302)
        from .models import Bareme
        self.assertTrue(Bareme.objects.filter(libelle="T").exists())


class EtatRemisesAccordeesTests(BaseCommerciale):
    def test_etat_liste_les_remises(self):
        from apps.reporting import statistiques

        from .models import Bareme

        Bareme.objects.create(type_bareme="REMISE", sens="CLIENT", libelle="Fidélité", taux=10)
        doc = Document.objects.create(type_document=Document.FACTURE, tiers=self.client_)
        LigneDocument.objects.create(document=doc, article=self.article, quantite=10, prix_unitaire=1000)
        doc.recalculer()
        doc.valider()
        import datetime

        cols, lignes = statistiques.remises_accordees(datetime.date(2000, 1, 1), datetime.date(2100, 1, 1))
        self.assertEqual(len(lignes), 1)
        self.assertEqual(lignes[0]["remise"], 10)
        self.assertEqual(lignes[0]["montant_remise"], Decimal("1000"))      # 10 % de 10 000
        self.assertEqual(lignes[0]["bareme"], "Fidélité")


class CommissionsRepresentantsTests(BaseCommerciale):
    def test_commission_par_representant(self):
        import datetime

        from apps.reporting import statistiques

        from .models import Bareme

        self.client_.representant = "DUPONT"
        self.client_.save()
        Bareme.objects.create(type_bareme="COMMISSION", sens="CLIENT", libelle="Com. Dupont", representant="DUPONT", taux=3)
        doc = Document.objects.create(type_document=Document.FACTURE, tiers=self.client_)
        self.assertEqual(doc.representant, "DUPONT")                    # repris de la fiche du tiers
        LigneDocument.objects.create(document=doc, article=self.article, quantite=10, prix_unitaire=1000)
        doc.recalculer()
        doc.valider()
        cols, lignes = statistiques.commissions(datetime.date(2000, 1, 1), datetime.date(2100, 1, 1))
        rep = next(l for l in lignes if l["representant"] == "DUPONT")
        self.assertEqual(rep["base"], Decimal("10000"))                # 10 × 1000, sans remise
        self.assertEqual(rep["commission"], Decimal("300"))            # 3 % de 10 000

    def test_ventes_nettes_et_nombre_de_pieces_par_representant(self):
        from apps.reporting import statistiques

        aujourd_hui = timezone.localdate()
        debut = aujourd_hui.replace(month=1, day=1)
        fin = aujourd_hui.replace(month=12, day=31)
        facture_alice = self.document(
            Document.FACTURE, self.client_, quantite=2, prix=1000,
            representant="ALICE", date=aujourd_hui,
        ).valider()
        self.document(
            Document.FACTURE, self.client_, quantite=1, prix=1000,
            representant="BOB", date=aujourd_hui,
        ).valider()
        avoir = facture_alice.transformer(Document.AVOIR)
        ligne_avoir = avoir.lignes.get()
        ligne_avoir.quantite = Decimal("1")
        ligne_avoir.save()
        avoir.recalculer()
        avoir.valider()

        etat = statistiques.calculer("ventes_representants", debut, fin)
        alice = next(ligne for ligne in etat["lignes"] if ligne["representant"] == "ALICE")
        bob = next(ligne for ligne in etat["lignes"] if ligne["representant"] == "BOB")
        self.assertEqual(
            (alice["nb_factures"], alice["nb_avoirs_retours"], alice["nb_pieces"]),
            (1, 1, 2),
        )
        self.assertEqual(
            (alice["ca_facture_ht"], alice["avoirs_retours_ht"], alice["ca_ht_net"]),
            (Decimal("2000"), Decimal("1000"), Decimal("1000")),
        )
        self.assertEqual((bob["nb_factures"], bob["nb_avoirs_retours"], bob["nb_pieces"]), (1, 0, 1))
        self.assertEqual(bob["ca_ht_net"], Decimal("1000"))
        self.assertEqual(etat["totaux"]["ca_ht_net"], Decimal("2000"))

    def test_export_xlsx_ventes_representants_conserve_valeurs_et_filtres(self):
        from io import BytesIO

        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from openpyxl import load_workbook

        aujourd_hui = timezone.localdate()
        debut = aujourd_hui.replace(month=1, day=1)
        fin = aujourd_hui.replace(month=12, day=31)
        facture_alice = self.document(
            Document.FACTURE, self.client_, quantite=2, prix=1000,
            representant="ALICE", date=aujourd_hui,
        ).valider()
        self.document(
            Document.FACTURE, self.client_, quantite=1, prix=1000,
            representant="BOB", date=aujourd_hui,
        ).valider()
        avoir = facture_alice.transformer(Document.AVOIR)
        ligne_avoir = avoir.lignes.get()
        ligne_avoir.quantite = Decimal("1")
        ligne_avoir.save()
        avoir.recalculer()
        avoir.valider()

        self.client.force_login(get_user_model().objects.create_superuser("export-representants", "", "pwd"))
        url = reverse("commercial:statistique", args=["ventes_representants"])
        filtres = {
            # La boîte de sélection affiche les critères tant que l'utilisateur n'a pas
            # confirmé « OK ». Le bouton d'export appartient à l'état calculé, après validation.
            "ok": "1",
            "date_debut": debut.isoformat(),
            "date_fin": fin.isoformat(),
            "tiers": str(self.client_.pk),
        }
        page = self.client.get(url, filtres)
        self.assertContains(page, "Exporter Excel")
        self.assertIn(f"tiers={self.client_.pk}", page.context["export_xlsx_url"])

        reponse = self.client.get(url, {**filtres, "export": "xlsx"})
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(
            reponse["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn(".xlsx", reponse["Content-Disposition"])

        classeur = load_workbook(BytesIO(reponse.content), data_only=True)
        feuille = classeur.active
        self.assertEqual(feuille.title, "Ventes par représentant")
        self.assertEqual(feuille.freeze_panes, "A2")
        self.assertEqual(feuille.auto_filter.ref, "A1:G4")
        self.assertEqual(
            [feuille.cell(row=1, column=colonne).value for colonne in range(1, 8)],
            ["Représentant", "Factures", "Avoirs / retours", "Pièces",
             "CA facturé HT", "Avoirs / retours HT", "CA net HT"],
        )
        self.assertEqual(
            [feuille.cell(row=2, column=colonne).value for colonne in range(1, 8)],
            ["ALICE", 1, 1, 2, 2000, 1000, 1000],
        )
        self.assertEqual(
            [feuille.cell(row=3, column=colonne).value for colonne in range(1, 8)],
            ["BOB", 1, 0, 1, 1000, 0, 1000],
        )
        self.assertEqual(
            [feuille.cell(row=4, column=colonne).value for colonne in range(1, 8)],
            ["Total", None, None, None, 3000, 1000, 2000],
        )
        self.assertIsInstance(feuille["E2"].value, (int, float))
        self.assertIsInstance(feuille["G4"].value, (int, float))
        classeur.close()

    def test_representant_manuel_transmis_aux_documents_transformes(self):
        self.client_.representant = "DUPONT"
        self.client_.save()
        devis = Document.objects.create(
            type_document=Document.DEVIS, tiers=self.client_, representant="MARTIN",
        )
        LigneDocument.objects.create(document=devis, article=self.article, quantite=2, prix_unitaire=1000)
        devis.recalculer()
        devis.valider()

        commande = devis.transformer(Document.COMMANDE)
        self.assertEqual(commande.representant, "MARTIN")
        commande.valider()

        livraison = commande.transformer(Document.LIVRAISON)
        self.assertEqual(livraison.representant, "MARTIN")



class RepresentantDocumentsInterfaceTests(BaseCommerciale):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from django.contrib.auth import get_user_model

        cls.user = get_user_model().objects.create_superuser("representant-ui", "", "pwd")

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_representant_client_preselectionne_et_visible_dans_la_saisie(self):
        from .forms import DocumentForm

        self.client_.representant = "DUPONT"
        self.client_.save()
        document = Document(type_document=Document.FACTURE, tiers=self.client_)
        form = DocumentForm(instance=document, type_document=Document.FACTURE)
        self.assertEqual(form["representant"].value(), "DUPONT")

        response = self.client.get(
            reverse("commercial:document_create", args=[Document.FACTURE]),
            {"tiers": self.client_.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="id_representant"')
        self.assertContains(response, 'value="DUPONT"')
        self.assertEqual(response.context["tiers_json"][self.client_.pk]["representant"], "DUPONT")

    def test_representant_saisi_manuellement_est_prioritaire(self):
        from .forms import DocumentForm

        self.client_.representant = "DUPONT"
        self.client_.save()
        form = DocumentForm(
            data={
                "tiers": str(self.client_.pk),
                "representant": "MARTIN",
                "payeur": "",
                "date": timezone.localdate().isoformat(),
                "date_echeance": "",
                "depot": str(self.depot.pk),
                "reference_externe": "",
                "notes": "",
            },
            instance=Document(type_document=Document.FACTURE),
            type_document=Document.FACTURE,
        )
        self.assertTrue(form.is_valid(), form.errors)
        document = form.save(commit=False)
        document.save()
        self.assertEqual(document.representant, "MARTIN")

    def test_representant_absent_des_documents_achat(self):
        from .forms import DocumentForm

        form = DocumentForm(
            instance=Document(type_document=Document.ACHAT_FACTURE, tiers=self.fournisseur),
            type_document=Document.ACHAT_FACTURE,
        )
        self.assertNotIn("representant", form.fields)

    def test_representant_visible_dans_detail_impression_et_liste(self):
        document = Document.objects.create(
            type_document=Document.FACTURE,
            tiers=self.client_,
            representant="DUPONT",
        )
        LigneDocument.objects.create(
            document=document,
            article=self.article,
            quantite=1,
            prix_unitaire=1000,
        )
        document.recalculer()

        detail = self.client.get(reverse("commercial:document_detail", args=[document.pk]))
        self.assertContains(detail, "Représentant")
        self.assertContains(detail, "DUPONT")

        impression = self.client.get(reverse("commercial:document_print", args=[document.pk]))
        self.assertContains(impression, "Représentant : DUPONT")

        liste = self.client.get(reverse("commercial:documents", args=["ventes"]), {"q": "DUPONT"})
        self.assertEqual([d.pk for d in liste.context["object_list"]], [document.pk])
        self.assertContains(liste, "Représentant")
        self.assertContains(liste, "tri=representant")

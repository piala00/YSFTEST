"""Tests du cycle de vie des pneus et de la réservation du stock."""
import datetime
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse

from apps.commercial.models import Tiers
from apps.core.models import Exercice
from apps.garage.models import ControleUsurePneu, MouvementPneu, Pneu
from apps.garage.models_magasin import AchatMagasin, ArticleMagasin, LigneAchatMagasin, MouvementMagasin, sortir
from apps.transport.models import Vehicule


class PneusTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)
        cls.date = Exercice.objects.first().date_debut + datetime.timedelta(days=10)
        cls.vehicule = Vehicule.objects.create(immatriculation="PNEU-TEST-01", nombre_places=30)
        cls.fournisseur = Tiers.objects.create(
            code="FOURN-PNEU-TEST", nom="Fournisseur pneus fictif", type_tiers=Tiers.FOURNISSEUR,
        )
        cls.article = ArticleMagasin.objects.create(
            code="PNEU-315-TEST", designation="Pneu 315/80 R22.5", categorie=ArticleMagasin.PNEU,
        )
        achat = AchatMagasin.objects.create(
            date=cls.date, fournisseur=cls.fournisseur, facture="FACT-PNEU-TEST", paiement=AchatMagasin.COMPTE,
        )
        LigneAchatMagasin.objects.create(
            achat=achat, destination=LigneAchatMagasin.STOCK, article=cls.article,
            quantite=3, prix_unitaire=100000,
        )
        achat.valider()

    def creer_pneu(self, suffixe):
        return Pneu(
            article=self.article, numero_serie=f"SERIE-PNEU-{suffixe}",
            marque="Michelin", modele="X Multi", dimension="315/80 R22.5",
            date_achat=self.date, prix_achat=100000,
        ).enregistrer()

    def test_stock_reserve_et_sortie_comptable_une_seule_fois(self):
        pneu = self.creer_pneu("RESERVE")
        self.article.refresh_from_db()
        self.assertEqual(self.article.quantite, 3)
        with self.assertRaisesMessage(ValidationError, "stock libre"):
            sortir(self.article, 3, date=self.date)
        self.article.refresh_from_db()
        self.assertEqual(self.article.quantite, 3)
        pneu.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        self.article.refresh_from_db()
        self.assertEqual(self.article.quantite, 2)
        mouvement_pose = pneu.mouvements.get(type=MouvementPneu.POSE)
        self.assertIsNotNone(mouvement_pose.ecriture_id)
        self.assertEqual(MouvementMagasin.objects.filter(article=self.article, sens=MouvementMagasin.SORTIE).count(), 1)

    def test_cycle_pose_depose_remontage_et_cumul_kilometrique(self):
        pneu = self.creer_pneu("CYCLE")
        pneu.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        pneu.demonter(date=self.date + datetime.timedelta(days=30), kilometrage=100500, motif="Permutation")
        pneu.monter(
            self.vehicule, "AV_D", date=self.date + datetime.timedelta(days=31),
            kilometrage=100600, motif="Rotation des pneus",
        )
        pneu.demonter(date=self.date + datetime.timedelta(days=60), kilometrage=101000)
        pneu.refresh_from_db()
        self.article.refresh_from_db()
        self.assertEqual(pneu.statut, Pneu.USAGE)
        self.assertEqual(pneu.kilometrage_cumule, 900)
        self.assertEqual(self.article.quantite, 2)
        self.assertEqual(
            list(pneu.mouvements.values_list("type", flat=True)),
            [MouvementPneu.RECEPTION, MouvementPneu.POSE, MouvementPneu.DEPOSE, MouvementPneu.POSE, MouvementPneu.DEPOSE],
        )
        self.assertEqual(MouvementMagasin.objects.filter(article=self.article, sens=MouvementMagasin.SORTIE).count(), 1)

    def test_position_occupee_et_compteur_regressif_refuses(self):
        premier = self.creer_pneu("POSITION-1")
        second = self.creer_pneu("POSITION-2")
        premier.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        with self.assertRaisesMessage(ValidationError, "déjà occupée"):
            second.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        second.monter(self.vehicule, "AV_D", date=self.date, kilometrage=100000)
        with self.assertRaisesMessage(ValidationError, "au moins égal"):
            second.demonter(date=self.date + datetime.timedelta(days=1), kilometrage=99999)
        second.refresh_from_db()
        self.assertEqual(second.statut, Pneu.MONTE)
        self.assertEqual(second.position, "AV_D")

    def test_reforme_d_un_pneu_neuf_sort_le_stock_et_comptabilise(self):
        pneu = self.creer_pneu("REFORME")
        pneu.reformer(date=self.date + datetime.timedelta(days=1), motif="Défaut constaté à la réception")
        pneu.refresh_from_db()
        self.article.refresh_from_db()
        self.assertEqual(pneu.statut, Pneu.REFORME)
        self.assertEqual(self.article.quantite, 2)
        mouvement = pneu.mouvements.get(type=MouvementPneu.REFORME)
        self.assertIsNotNone(mouvement.ecriture_id)

    def test_quatrieme_pneu_refuse_sans_stock_disponible(self):
        self.creer_pneu("STOCK-1")
        self.creer_pneu("STOCK-2")
        self.creer_pneu("STOCK-3")
        with self.assertRaisesMessage(ValidationError, "aucun pneu libre"):
            self.creer_pneu("STOCK-4")

    def test_ecrans_liste_et_historique(self):
        pneu = self.creer_pneu("ECRAN")
        utilisateur = get_user_model().objects.create_superuser("pneus-admin", "pneus@example.com", "x")
        self.client.force_login(utilisateur)
        self.assertEqual(self.client.get(reverse("garage:pneus")).status_code, 200)
        reponse = self.client.get(reverse("garage:pneu_detail", args=[pneu.pk]))
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, pneu.numero_serie)
        self.assertContains(reponse, "Entrée en stock")
        pneu.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        pneu.enregistrer_controle_usure(
            date=self.date + datetime.timedelta(days=2), kilometrage=100200,
            profondeur_mm=Decimal("2.5"), motif="Contrôle périodique",
        )
        alertes = self.client.get(reverse("garage:pneus") + "?alerte=1")
        self.assertEqual(alertes.status_code, 200)
        self.assertContains(alertes, "Remplacement à prévoir")
        detail = self.client.get(reverse("garage:pneu_detail", args=[pneu.pk]))
        self.assertContains(detail, "Contrôle de profondeur de sculpture")
        self.assertContains(detail, "2.5")
        self.assertContains(detail, "Remplacement à prévoir")


    def test_controle_usure_declenche_alerte_sans_nouvelle_sortie_comptable(self):
        pneu = self.creer_pneu("USURE-ALERTE")
        pneu.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        sorties_avant = MouvementMagasin.objects.filter(
            article=self.article, sens=MouvementMagasin.SORTIE,
        ).count()
        mouvements_avant = pneu.mouvements.count()
        controle = pneu.enregistrer_controle_usure(
            date=self.date + datetime.timedelta(days=5), kilometrage=100250,
            profondeur_mm=Decimal("2.5"), motif="Contrôle périodique",
        )
        pneu.refresh_from_db()
        self.assertTrue(controle.alerte_remplacement)
        self.assertTrue(pneu.alerte_remplacement)
        self.assertEqual(controle.seuil_applique_mm, Decimal("3.0"))
        self.assertEqual(controle.profondeur_mm, Decimal("2.5"))
        self.assertEqual(MouvementMagasin.objects.filter(
            article=self.article, sens=MouvementMagasin.SORTIE,
        ).count(), sorties_avant)
        self.assertEqual(pneu.mouvements.count(), mouvements_avant)
        self.assertEqual(ArticleMagasin.objects.get(pk=self.article.pk).quantite, Decimal("2"))

    def test_controle_usure_historise_le_seuil_applique(self):
        pneu = self.creer_pneu("USURE-SEUIL")
        pneu.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        premier = pneu.enregistrer_controle_usure(
            date=self.date + datetime.timedelta(days=2), kilometrage=100100,
            profondeur_mm=Decimal("4.5"),
        )
        self.assertFalse(premier.alerte_remplacement)
        pneu.seuil_remplacement_mm = Decimal("5.0")
        pneu.save(update_fields=["seuil_remplacement_mm"])
        second = pneu.enregistrer_controle_usure(
            date=self.date + datetime.timedelta(days=4), kilometrage=100200,
            profondeur_mm=Decimal("4.5"),
        )
        self.assertEqual(premier.seuil_applique_mm, Decimal("3.0"))
        self.assertFalse(premier.alerte_remplacement)
        self.assertEqual(second.seuil_applique_mm, Decimal("5.0"))
        self.assertTrue(second.alerte_remplacement)

    def test_controle_usure_refuse_compteur_et_date_regressifs(self):
        pneu = self.creer_pneu("USURE-REGRESSION")
        pneu.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        pneu.enregistrer_controle_usure(
            date=self.date + datetime.timedelta(days=5), kilometrage=100500,
            profondeur_mm=Decimal("4.0"),
        )
        with self.assertRaisesMessage(ValidationError, "inférieur au dernier contrôle"):
            pneu.enregistrer_controle_usure(
                date=self.date + datetime.timedelta(days=6), kilometrage=100499,
                profondeur_mm=Decimal("3.8"),
            )
        with self.assertRaisesMessage(ValidationError, "ne peut précéder le dernier relevé"):
            pneu.enregistrer_controle_usure(
                date=self.date + datetime.timedelta(days=4), kilometrage=100600,
                profondeur_mm=Decimal("3.7"),
            )
        self.assertEqual(ControleUsurePneu.objects.filter(pneu=pneu).count(), 1)

    def test_historique_et_controles_refusent_les_mutations_queryset(self):
        pneu = self.creer_pneu("IMMUTABLE-QUERYSET")
        pneu.monter(self.vehicule, "AV_G", date=self.date, kilometrage=100000)
        mouvement = pneu.mouvements.get(type=MouvementPneu.POSE)
        controle = pneu.enregistrer_controle_usure(
            date=self.date + datetime.timedelta(days=2), kilometrage=100100,
            profondeur_mm=Decimal("4.0"), motif="Contrôle immuable",
        )

        with self.assertRaisesMessage(ValidationError, "historique des pneus est immuable"):
            MouvementPneu.objects.filter(pk=mouvement.pk).update(motif="altération")
        with self.assertRaisesMessage(ValidationError, "suppression en masse"):
            MouvementPneu.objects.filter(pk=mouvement.pk).delete()
        with self.assertRaisesMessage(ValidationError, "historique des pneus est immuable"):
            ControleUsurePneu.objects.filter(pk=controle.pk).update(profondeur_mm=Decimal("9.9"))
        with self.assertRaisesMessage(ValidationError, "suppression en masse"):
            ControleUsurePneu.objects.filter(pk=controle.pk).delete()

        mouvement.refresh_from_db()
        controle.refresh_from_db()
        self.assertEqual(mouvement.motif, "")
        self.assertEqual(controle.profondeur_mm, Decimal("4.0"))
        self.assertEqual(MouvementPneu.objects.filter(pk=mouvement.pk).count(), 1)
        self.assertEqual(ControleUsurePneu.objects.filter(pk=controle.pk).count(), 1)

    def test_controle_usure_refuse_pneu_non_monte(self):
        pneu = self.creer_pneu("USURE-STOCK")
        with self.assertRaisesMessage(ValidationError, "exige un pneu actuellement monté"):
            pneu.enregistrer_controle_usure(
                date=self.date, kilometrage=0, profondeur_mm=Decimal("6.0"),
            )
        self.assertFalse(ControleUsurePneu.objects.filter(pneu=pneu).exists())


@skipUnlessDBFeature("has_select_for_update")
class PneusConcurrentTests(TransactionTestCase):
    def setUp(self):
        call_command("init_erp", "--activite", "transport", verbosity=0)
        self.date = Exercice.objects.first().date_debut + datetime.timedelta(days=10)
        self.vehicule = Vehicule.objects.create(immatriculation="PNEU-CONCURRENT", nombre_places=30)
        fournisseur = Tiers.objects.create(
            code="FOURN-PNEU-CONC", nom="Fournisseur pneus concurrent", type_tiers=Tiers.FOURNISSEUR,
        )
        article = ArticleMagasin.objects.create(
            code="PNEU-CONC", designation="Pneu concurrent", categorie=ArticleMagasin.PNEU,
        )
        achat = AchatMagasin.objects.create(
            date=self.date, fournisseur=fournisseur, facture="FACT-PNEU-CONC", paiement=AchatMagasin.COMPTE,
        )
        LigneAchatMagasin.objects.create(
            achat=achat, destination=LigneAchatMagasin.STOCK, article=article,
            quantite=2, prix_unitaire=90000,
        )
        achat.valider()
        self.article_id = article.pk
        self.pneus = [
            Pneu(article=article, numero_serie=f"PNEU-CONC-{i}", dimension="315/80 R22.5", date_achat=self.date).enregistrer()
            for i in (1, 2)
        ]

    def test_deux_pneus_ne_peuvent_occuper_la_meme_position_concurremment(self):
        barriere = Barrier(2, timeout=20)

        def monter(pneu_id):
            close_old_connections()
            try:
                connexion = connections["default"]
                if connexion.vendor in ("microsoft", "mssql"):
                    with connexion.cursor() as curseur:
                        curseur.execute("SET LOCK_TIMEOUT 15000")
                pneu = Pneu.objects.get(pk=pneu_id)
                vehicule = Vehicule.objects.get(pk=self.vehicule.pk)
                barriere.wait()
                try:
                    pneu.monter(vehicule, "AV_G", date=self.date, kilometrage=50000)
                    return "monte"
                except ValidationError:
                    return "refuse"
            finally:
                connections["default"].close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            resultats = [f.result(timeout=45) for f in (
                pool.submit(monter, self.pneus[0].pk),
                pool.submit(monter, self.pneus[1].pk),
            )]
        self.assertEqual(sorted(resultats), ["monte", "refuse"])
        self.assertEqual(Pneu.objects.filter(statut=Pneu.MONTE, vehicule=self.vehicule, position="AV_G").count(), 1)
        self.assertEqual(MouvementMagasin.objects.filter(article_id=self.article_id, sens=MouvementMagasin.SORTIE).count(), 1)
        self.assertEqual(ArticleMagasin.objects.get(pk=self.article_id).quantite, 1)

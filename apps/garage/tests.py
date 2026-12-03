import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from apps.commercial.models import Tiers
from apps.comptabilite.models import Journal, LigneEcriture
from apps.transport.models import Vehicule

from .models import LigneReparation, OrdreReparation, PleinCarburant


def solde_vehicule(vehicule, prefixe):
    return sum((l.debit - l.credit for l in LigneEcriture.objects.filter(vehicule=vehicule, compte__numero__startswith=prefixe)),
               Decimal(0))


class GarageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)
        cls.car = Vehicule.objects.create(immatriculation="LT 1", nombre_places=30)
        cls.caisse = Journal.objects.get(code="CA")
        cls.station = Tiers.objects.create(code="STATION", nom="Station fictive", type_tiers=Tiers.FOURNISSEUR)

    def test_pleins_et_consommation(self):
        j = datetime.date(2026, 3, 1)
        PleinCarburant(vehicule=self.car, date=j, litres=200, prix_litre=840, kilometrage=10000, caisse=self.caisse).enregistrer()
        p2 = PleinCarburant(vehicule=self.car, date=j + datetime.timedelta(days=2), litres=100, prix_litre=840, kilometrage=10400,
                            paiement="COMPTE", fournisseur=self.station).enregistrer()
        self.assertEqual(p2.montant, 84000)
        self.assertEqual(p2.consommation(), Decimal("25.0"))                  # 100 L pour 400 km
        self.assertEqual(p2.ecriture.journal.code, "AC")
        self.assertEqual(p2.ecriture.lignes.get(credit=84000).tiers, self.station)
        self.assertEqual(solde_vehicule(self.car, "6053"), 252000)
        with self.assertRaisesMessage(ValidationError, "Compteur inférieur"):
            PleinCarburant(vehicule=self.car, date=j + datetime.timedelta(days=3), litres=10, prix_litre=840, kilometrage=9000,
                           caisse=self.caisse).enregistrer()

    def test_reparation_cloturee_sur_le_vehicule(self):
        o = OrdreReparation.objects.create(vehicule=self.car, panne="Embrayage", date_entree=datetime.date(2026, 3, 1))
        LigneReparation.objects.create(ordre=o, designation="Disque d'embrayage", quantite=1, prix_unitaire=85000)
        LigneReparation.objects.create(ordre=o, nature=LigneReparation.MAIN_OEUVRE_EXTERNE, designation="Soudure",
                                       prix_unitaire=15000, paiement="COMPTE", fournisseur=self.station)
        LigneReparation.objects.create(ordre=o, nature=LigneReparation.MAIN_OEUVRE_INTERNE, designation="Mécanicien", prix_unitaire=10000)
        self.assertEqual((o.cout, o.cout_comptabilise), (110000, 100000))
        o.cloturer(caisse=self.caisse, date=datetime.date(2026, 3, 3))
        self.assertEqual((o.statut, o.immobilisation_jours), (OrdreReparation.CLOTURE, 2))
        self.assertEqual(solde_vehicule(self.car, "624"), 100000)            # main d'œuvre interne : déjà dans la paie
        self.assertEqual(o.ecriture.lignes.get(credit=15000).tiers, self.station)
        with self.assertRaises(ValidationError):
            o.cloturer(caisse=self.caisse)


def _solde(numero):
    return sum((l.debit - l.credit for l in LigneEcriture.objects.filter(compte__numero=numero)), Decimal(0))


class MagasinTests(TestCase):
    """Achat pour le stock (actif) puis sortie (charge du véhicule), achat direct pour un véhicule, immobilisation."""

    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)
        cls.bus = Vehicule.objects.create(immatriculation="BUS 005", nombre_places=30)
        cls.autre = Vehicule.objects.create(immatriculation="BUS 006", nombre_places=30)
        cls.fournisseur = Tiers.objects.create(code="PIECES", nom="Pièces Auto", type_tiers=Tiers.FOURNISSEUR)

    def achat(self, *lignes, paiement="COMPTE"):
        from .models_magasin import AchatMagasin, LigneAchatMagasin

        a = AchatMagasin.objects.create(fournisseur=self.fournisseur, facture="F-001", paiement=paiement)
        for l in lignes:
            LigneAchatMagasin.objects.create(achat=a, **l)
        return a.valider()

    def test_filtres_en_stock_puis_un_consomme_par_le_bus(self):
        from .models_magasin import ArticleMagasin, sortir

        filtre = ArticleMagasin.objects.create(code="FILT", designation="Filtre à huile", categorie=ArticleMagasin.PIECE)
        self.achat({"destination": "STOCK", "article": filtre, "quantite": 6, "prix_unitaire": 5000})
        filtre.refresh_from_db()
        self.assertEqual((filtre.quantite, filtre.cout_moyen, filtre.valeur), (6, 5000, 30000))
        self.assertEqual((_solde("338"), _solde("401") + _solde("4011"), _solde("624")), (30000, -30000, 0))  # pas de charge à l'achat
        sortir(filtre, 1, self.bus, "Vidange")
        filtre.refresh_from_db()
        self.assertEqual((filtre.quantite, _solde("338"), _solde("624")), (5, 25000, 5000))
        charge = LigneEcriture.objects.get(compte__numero="624")
        self.assertEqual(charge.vehicule, self.bus)
        with self.assertRaisesMessage(ValidationError, "en stock"):
            sortir(filtre, 10, self.bus)

    def test_cout_moyen_pondere(self):
        from .models_magasin import ArticleMagasin

        pneu = ArticleMagasin.objects.create(code="PNEU", designation="Pneu 315/80", categorie=ArticleMagasin.PNEU)
        self.achat({"destination": "STOCK", "article": pneu, "quantite": 2, "prix_unitaire": 100000})
        self.achat({"destination": "STOCK", "article": pneu, "quantite": 2, "prix_unitaire": 120000})
        pneu.refresh_from_db()
        self.assertEqual((pneu.quantite, pneu.cout_moyen), (4, 110000))

    def test_achat_direct_pour_un_vehicule_et_immobilisation(self):
        from apps.comptabilite.models import Compte

        compte_immo = Compte.objects.get_or_create(
            numero="244", defaults={"intitule": "Matériel et mobilier"})[0]
        self.achat({"destination": "VEHICULE", "designation": "Rétroviseur", "quantite": 1, "prix_unitaire": 15000, "vehicule": self.autre},
                   {"destination": "IMMOBILISATION", "designation": "Imprimante", "quantite": 1,
                    "prix_unitaire": 250000, "compte": compte_immo})
        self.assertEqual(LigneEcriture.objects.get(compte__numero="624").vehicule, self.autre)
        self.assertEqual(_solde("244"), 250000)                                  # actif, pas une charge
        with self.assertRaisesMessage(ValidationError, "classe 2"):
            self.achat({"destination": "IMMOBILISATION", "designation": "X", "quantite": 1, "prix_unitaire": 1,
                        "compte": Compte.objects.get_or_create(numero="605", defaults={"intitule": "x"})[0]})

    def test_immobilisation_sans_compte_classe_2_est_refusee_sans_ecriture(self):
        from .models_magasin import AchatMagasin, Immobilisation, LigneAchatMagasin

        achat = AchatMagasin.objects.create(
            fournisseur=self.fournisseur, facture="IMM-SANS-COMPTE", paiement=AchatMagasin.COMPTE,
        )
        ligne = LigneAchatMagasin.objects.create(
            achat=achat, destination=LigneAchatMagasin.IMMOBILISATION,
            designation="Équipement fictif", quantite=1, prix_unitaire=100000,
        )
        nombre_lignes_avant = LigneEcriture.objects.count()
        with self.assertRaisesMessage(ValidationError, "classe 2"):
            achat.valider()
        achat.refresh_from_db()
        self.assertEqual(achat.statut, AchatMagasin.BROUILLON)
        self.assertEqual(LigneEcriture.objects.count(), nombre_lignes_avant)
        self.assertFalse(Immobilisation.objects.filter(ligne_achat=ligne).exists())

    def test_emballages_pour_le_courrier_sans_vehicule(self):
        from .models_magasin import ArticleMagasin, sortir

        ruban = ArticleMagasin.objects.create(code="RUBAN", designation="Ruban adhésif", categorie=ArticleMagasin.EMBALLAGE)
        self.achat({"destination": "STOCK", "article": ruban, "quantite": 10, "prix_unitaire": 1000})
        sortir(ruban, 3, motif="Emballage des colis")
        self.assertEqual((_solde("335"), _solde("608")), (7000, 3000))

    def test_piece_du_magasin_sur_une_reparation(self):
        from .models_magasin import ArticleMagasin

        plaquette = ArticleMagasin.objects.create(code="PLAQ", designation="Plaquettes de frein")
        self.achat({"destination": "STOCK", "article": plaquette, "quantite": 4, "prix_unitaire": 8000})
        ordre = OrdreReparation.objects.create(vehicule=self.bus, panne="Freins")
        LigneReparation.objects.create(ordre=ordre, nature=LigneReparation.MAGASIN, article=plaquette, designation="Plaquettes",
                                       quantite=2, prix_unitaire=8000)
        LigneReparation.objects.create(ordre=ordre, nature=LigneReparation.MAIN_OEUVRE_EXTERNE, designation="Pose",
                                       quantite=1, prix_unitaire=5000)
        ordre.cloturer(caisse=Journal.objects.get(code="CA"))
        plaquette.refresh_from_db()
        self.assertEqual((plaquette.quantite, _solde("338")), (2, 16000))
        lignes_bus = LigneEcriture.objects.filter(vehicule=self.bus, compte__numero="624")
        self.assertEqual(sum(l.debit for l in lignes_bus), 16000 + 5000)          # pièces au coût moyen + pose

    def test_ecrans(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse

        from .models_magasin import ArticleMagasin

        self.client.force_login(get_user_model().objects.create_superuser("admin", "a@example.com", "x"))
        self.client.post(reverse("garage:magasin_stock"), {"code": "CART", "designation": "Carton", "categorie": "EMBALLAGE"})
        carton = ArticleMagasin.objects.get(code="CART")
        self.client.post(reverse("garage:magasin_achat"), {"fournisseur": self.fournisseur.pk, "paiement": "COMPTE",
                                                           "destination_0": "STOCK", "article_0": carton.pk, "quantite_0": "50",
                                                           "prix_0": "200"})
        carton.refresh_from_db()
        self.assertEqual(carton.quantite, 50)
        self.client.post(reverse("garage:magasin_sorties"), {"article": carton.pk, "quantite": "5"})
        carton.refresh_from_db()
        self.assertEqual(carton.quantite, 45)
        for nom in ("magasin_stock", "magasin_achats", "magasin_achat", "magasin_sorties"):
            self.assertEqual(self.client.get(reverse(f"garage:{nom}")).status_code, 200, nom)
        reponse_achat = self.client.get(reverse("garage:magasin_achat"))
        self.assertContains(reponse_achat, 'name="compte_0"')
        self.assertContains(reponse_achat, "Compte d'immobilisation")



class ImmobilisationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)
        cls.compte_immo = __import__("apps.comptabilite.models", fromlist=["Compte"]).Compte.objects.get_or_create(
            numero="244", defaults={"intitule": "Matériel et mobilier"})[0]
        Compte = __import__("apps.comptabilite.models", fromlist=["Compte"]).Compte
        cls.compte_amort = Compte.objects.get_or_create(numero="2844", defaults={"intitule": "Amortissement du matériel"})[0]
        cls.compte_dotation = Compte.objects.get_or_create(numero="6813", defaults={"intitule": "Dotations aux amortissements"})[0]
        cls.journal = Journal.objects.get(code="OD")
        cls.fournisseur = Tiers.objects.create(
            code="FOURN-IMM", nom="Fournisseur matériel fictif", type_tiers=Tiers.FOURNISSEUR,
        )
        def compte(numero, intitule):
            objet, _ = Compte.objects.get_or_create(numero=numero, defaults={"intitule": intitule})
            if not objet.actif:
                objet.actif = True
                objet.save(update_fields=["actif"])
            return objet
        cls.compte_485 = compte("485000", "Créances sur cessions d'immobilisations")
        cls.compte_414 = compte("414000", "Créances sur cessions courantes d'immobilisations")
        cls.compte_tresorerie = compte("521000", "Banque")
        cls.compte_tva_cession = compte("443000", "TVA facturée")
        cls.compte_81 = compte("812000", "Valeurs comptables des cessions corporelles")
        cls.compte_82 = compte("822000", "Produits des cessions corporelles")
        cls.compte_654 = compte("654000", "Valeurs comptables des cessions courantes")
        cls.compte_754 = compte("754000", "Produits des cessions courantes")
        cls.compte_2945 = compte("2945", "Dépréciations du matériel de transport")
        cls.compte_6914 = compte("6914", "Dotations aux dépréciations des immobilisations corporelles")
        cls.compte_7914 = compte("7914", "Reprises des dépréciations des immobilisations corporelles")
        cls.compte_853 = compte("853", "Dotations aux dépréciations HAO")
        cls.compte_863 = compte("863", "Reprises des dépréciations HAO")
        cls.compte_851 = compte("851000", "Dotations aux provisions réglementées")
        cls.compte_152 = compte("152000", "Plus-values de cession à réinvestir")
        cls.compte_861 = compte("861000", "Reprises de provisions réglementées")
        cls.journal_vente = Journal.objects.filter(type_journal=Journal.TYPE_VENTE).first()
        if cls.journal_vente is None:
            cls.journal_vente = Journal.objects.create(
                code="VT-IMM", intitule="Ventes immobilisations", type_journal=Journal.TYPE_VENTE,
            )
        cls.acquereur = Tiers.objects.create(
            code="ACHETEUR-IMM", nom="Acheteur de matériel", type_tiers=Tiers.CLIENT,
            compte_collectif=cls.compte_485,
        )
        cls.acquereur_courant = Tiers.objects.create(
            code="ACHETEUR-COURANT", nom="Acheteur courant", type_tiers=Tiers.CLIENT,
            compte_collectif=cls.compte_414,
        )
        cls.assureur = Tiers.objects.create(
            code="ASSUREUR-IMM", nom="Assureur matériel fictif", type_tiers=Tiers.FOURNISSEUR,
        )

    def fiche(self, **modifications):
        from .models_magasin import Immobilisation

        valeurs = {
            "designation": "Ordinateur de gestion",
            "date_acquisition": datetime.date(2026, 1, 1),
            "date_mise_en_service": datetime.date(2026, 1, 1),
            "valeur_origine": Decimal("120000"),
            "valeur_residuelle": Decimal("0"),
            "duree_mois": 12,
            "compte_immobilisation": self.compte_immo,
            "compte_amortissement": self.compte_amort,
            "compte_dotation": self.compte_dotation,
            "journal": self.journal,
        }
        valeurs.update(modifications)
        fiche = Immobilisation(**valeurs)
        fiche.full_clean()
        fiche.save()
        return fiche

    def test_lineaire_prorata_jours_rejoint_exactement_la_base(self):
        from .models_magasin import calculer_dotation

        fiche = self.fiche()
        periodes = [
            (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)),
            (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)),
            (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31)),
            (datetime.date(2026, 4, 1), datetime.date(2026, 4, 30)),
            (datetime.date(2026, 5, 1), datetime.date(2026, 5, 31)),
            (datetime.date(2026, 6, 1), datetime.date(2026, 6, 30)),
            (datetime.date(2026, 7, 1), datetime.date(2026, 7, 31)),
            (datetime.date(2026, 8, 1), datetime.date(2026, 8, 31)),
            (datetime.date(2026, 9, 1), datetime.date(2026, 9, 30)),
            (datetime.date(2026, 10, 1), datetime.date(2026, 10, 31)),
            (datetime.date(2026, 11, 1), datetime.date(2026, 11, 30)),
            (datetime.date(2026, 12, 1), datetime.date(2026, 12, 31)),
        ]
        montants = [calculer_dotation(fiche, debut, fin) for debut, fin in periodes]
        self.assertEqual(sum(montants, Decimal("0")), Decimal("120000"))
        self.assertEqual(montants[0] + montants[-1], Decimal("20384"))

    def test_dotations_contigues_creent_des_ecritures_equilibrees(self):
        from .models_magasin import comptabiliser_dotation, calculer_dotation

        fiche = self.fiche()
        premiere = comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        self.assertEqual(premiere.montant, calculer_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31)))
        lignes = list(LigneEcriture.objects.filter(ecriture=premiere.ecriture).select_related("compte"))
        self.assertEqual(sum((l.debit for l in lignes), Decimal("0")), premiere.montant)
        self.assertEqual(sum((l.credit for l in lignes), Decimal("0")), premiere.montant)
        self.assertEqual(LigneEcriture.objects.get(ecriture=premiere.ecriture, compte=self.compte_dotation).debit, premiere.montant)
        self.assertEqual(LigneEcriture.objects.get(ecriture=premiere.ecriture, compte=self.compte_amort).credit, premiere.montant)
        with self.assertRaisesMessage(ValidationError, "commencer le 01/02/2026"):
            comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        with self.assertRaisesMessage(ValidationError, "commencer le 01/02/2026"):
            comptabiliser_dotation(fiche, datetime.date(2026, 2, 2), datetime.date(2026, 2, 28))
        seconde = comptabiliser_dotation(fiche, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        self.assertEqual(seconde.date_debut, datetime.date(2026, 2, 1))
        fiche.refresh_from_db()
        self.assertEqual(fiche.valeur_nette_comptable, Decimal("120000") - premiere.montant - seconde.montant)

    def test_achat_magasin_cree_une_fiche_liee_a_la_piece_et_a_lecriture(self):
        from .models_magasin import AchatMagasin, Immobilisation, LigneAchatMagasin

        achat = AchatMagasin.objects.create(
            fournisseur=self.fournisseur, facture="IMM-FACT-001", paiement=AchatMagasin.COMPTE,
        )
        ligne = LigneAchatMagasin.objects.create(
            achat=achat, destination=LigneAchatMagasin.IMMOBILISATION,
            designation="Imprimante réseau", quantite=1, prix_unitaire=250000, compte=self.compte_immo,
        )
        achat.valider()
        fiche = Immobilisation.objects.get(ligne_achat=ligne)
        self.assertEqual(fiche.valeur_origine, Decimal("250000"))
        self.assertEqual(fiche.compte_immobilisation, self.compte_immo)
        self.assertEqual(fiche.ecriture_acquisition, achat.ecriture)
        self.assertEqual(fiche.designation, "Imprimante réseau")

    def test_refuse_periode_hors_duree_et_compte_incompatible(self):
        from .models_magasin import calculer_dotation

        fiche = self.fiche()
        with self.assertRaises(ValidationError):
            calculer_dotation(fiche, datetime.date(2025, 12, 1), datetime.date(2025, 12, 31))
        with self.assertRaises(ValidationError):
            calculer_dotation(fiche, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
        compte_charge = __import__("apps.comptabilite.models", fromlist=["Compte"]).Compte.objects.get_or_create(
            numero="605", defaults={"intitule": "Charge fictive"})[0]
        fiche.compte_amortissement = compte_charge
        with self.assertRaises(ValidationError):
            fiche.full_clean()

    def test_echec_journal_ferme_ne_cree_aucune_dotation(self):
        from .models_magasin import DotationAmortissement, comptabiliser_dotation

        fiche = self.fiche()
        self.journal.cloture_au = datetime.date(2026, 1, 31)
        self.journal.save(update_fields=["cloture_au"])
        with self.assertRaises(ValidationError):
            comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        self.assertEqual(DotationAmortissement.objects.filter(immobilisation=fiche).count(), 0)
        self.assertEqual(LigneEcriture.objects.filter(ecriture__origine__startswith=f"AM:{fiche.uid.hex}").count(), 0)

    def test_ecrans_du_fichier_et_du_detail(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import Immobilisation

        utilisateur = get_user_model().objects.create_superuser("admin-immob", "immob@example.com", "x")
        self.client.force_login(utilisateur)
        fiche = self.fiche()
        self.assertEqual(self.client.get(reverse("garage:immobilisations")).status_code, 200)
        self.assertEqual(self.client.get(reverse("garage:immobilisation_detail", args=[fiche.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("garage:immobilisation_creer")).status_code, 200)

    def test_valeur_origine_nulle_refusee(self):
        from .models_magasin import Immobilisation

        fiche = Immobilisation(
            designation="Bien sans valeur", date_acquisition=datetime.date(2026, 1, 1),
            valeur_origine=Decimal("0"), compte_immobilisation=self.compte_immo,
        )
        with self.assertRaises(ValidationError):
            fiche.full_clean()


    def test_cession_hao_cree_facture_et_sortie_equilibrees_avec_tva_explicite(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_dotation, comptabiliser_sortie

        fiche = self.fiche()
        comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        sortie = comptabiliser_sortie(
            fiche, SortieImmobilisation.CESSION, datetime.date(2026, 2, 1),
            self.journal, self.compte_81, utilisateur=None,
            mode_comptable=SortieImmobilisation.HAO, prix_cession=Decimal("120000"),
            montant_tva=Decimal("19200"), compte_produit_cession=self.compte_82,
            compte_contrepartie=self.compte_485, compte_tva=self.compte_tva_cession,
            tiers=self.acquereur, journal_vente=self.journal_vente,
            reference_document="FACT-CES-001",
        )
        self.assertEqual(sortie.amortissements_cumules, Decimal("10192"))
        self.assertEqual(sortie.valeur_nette_comptable, Decimal("109808"))
        self.assertEqual(sortie.resultat_cession, Decimal("10192"))
        vente = list(LigneEcriture.objects.filter(ecriture=sortie.ecriture_vente))
        self.assertEqual(sum((l.debit for l in vente), Decimal("0")), Decimal("139200"))
        self.assertEqual(sum((l.credit for l in vente), Decimal("0")), Decimal("139200"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_vente, compte=self.compte_485).tiers,
                         self.acquereur)
        sortie_lignes = list(LigneEcriture.objects.filter(ecriture=sortie.ecriture_sortie))
        self.assertEqual(sum((l.debit for l in sortie_lignes), Decimal("0")), Decimal("120000"))
        self.assertEqual(sum((l.credit for l in sortie_lignes), Decimal("0")), Decimal("120000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_sortie, compte=self.compte_81).debit,
                         Decimal("109808"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_sortie, compte=self.compte_amort).debit,
                         Decimal("10192"))
        self.assertTrue(hasattr(fiche, "sortie"))
        with self.assertRaisesMessage(ValidationError, "ne peut plus recevoir de dotation"):
            comptabiliser_dotation(fiche, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))

    def test_cession_courante_utilise_654_754_et_tresorerie(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_sortie

        fiche = self.fiche()
        sortie = comptabiliser_sortie(
            fiche, SortieImmobilisation.CESSION, datetime.date(2026, 1, 1),
            self.journal, self.compte_654, mode_comptable=SortieImmobilisation.COURANTE,
            prix_cession=Decimal("90000"), compte_produit_cession=self.compte_754,
            compte_contrepartie=self.compte_tresorerie, journal_vente=self.journal_vente,
            reference_document="FACT-CES-COURANTE",
        )
        self.assertEqual(sortie.ecriture_vente.journal.type_journal, Journal.TYPE_VENTE)
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_vente, compte=self.compte_tresorerie).debit,
                         Decimal("90000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_vente, compte=self.compte_754).credit,
                         Decimal("90000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_sortie, compte=self.compte_654).debit,
                         Decimal("120000"))
        self.assertEqual(sortie.ecriture_sortie.total_debit, sortie.ecriture_sortie.total_credit)

    def test_mise_au_rebut_sans_contrepartie_solde_le_bien(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_sortie

        fiche = self.fiche()
        sortie = comptabiliser_sortie(
            fiche, SortieImmobilisation.REBUT, datetime.date(2026, 1, 1),
            self.journal, self.compte_81, mode_comptable=SortieImmobilisation.HAO,
            motif="PV-REBUT-001",
        )
        self.assertIsNone(sortie.ecriture_vente)
        self.assertEqual(sortie.ecriture_sortie.total_debit, Decimal("120000"))
        self.assertEqual(sortie.ecriture_sortie.total_credit, Decimal("120000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_sortie, compte=self.compte_81).debit,
                         Decimal("120000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=sortie.ecriture_sortie, compte=self.compte_immo).credit,
                         Decimal("120000"))

    def test_destruction_assuree_indemnite_ulterieure_82_485(self):
        from .models_magasin import (
            SortieImmobilisation, comptabiliser_indemnite_assurance, comptabiliser_sortie,
        )

        fiche = self.fiche()
        sortie = comptabiliser_sortie(
            fiche, SortieImmobilisation.REBUT_ASSURE, datetime.date(2026, 1, 1),
            self.journal, self.compte_81, mode_comptable=SortieImmobilisation.HAO,
            motif="Accident — véhicule irréparable", reference_document="PV-SIN-001",
        )
        self.assertIsNotNone(sortie.ecriture_sortie_id)
        self.assertIsNone(sortie.ecriture_indemnite_id)
        self.assertEqual(sortie.ecriture_sortie.total_debit, sortie.ecriture_sortie.total_credit)

        with self.assertRaisesMessage(ValidationError, "ne peut précéder"):
            comptabiliser_indemnite_assurance(
                sortie, datetime.date(2025, 12, 31), Decimal("60000"),
                self.compte_82, self.compte_485, self.journal,
                tiers_assureur=self.assureur, reference_indemnisation="ACCORD-ASS-001",
            )
        sortie.refresh_from_db()
        self.assertIsNone(sortie.ecriture_indemnite_id)

        sortie = comptabiliser_indemnite_assurance(
            sortie, datetime.date(2026, 1, 15), Decimal("60000"),
            self.compte_82, self.compte_485, self.journal,
            tiers_assureur=self.assureur, reference_indemnisation="ACCORD-ASS-001",
        )
        self.assertEqual(sortie.ecriture_indemnite.date, datetime.date(2026, 1, 15))
        self.assertEqual(sortie.ecriture_indemnite.total_debit, Decimal("60000"))
        self.assertEqual(sortie.ecriture_indemnite.total_credit, Decimal("60000"))
        ligne_creance = LigneEcriture.objects.get(
            ecriture=sortie.ecriture_indemnite, compte=self.compte_485,
        )
        self.assertEqual(ligne_creance.debit, Decimal("60000"))
        self.assertEqual(ligne_creance.tiers, self.assureur)
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=sortie.ecriture_indemnite, compte=self.compte_82).credit,
            Decimal("60000"),
        )
        self.assertEqual(sortie.ecriture_indemnite.lignes.count(), 2)
        with self.assertRaisesMessage(ValidationError, "déjà comptabilisée"):
            comptabiliser_indemnite_assurance(
                sortie, datetime.date(2026, 1, 16), Decimal("60000"),
                self.compte_82, self.compte_485, self.journal,
                tiers_assureur=self.assureur, reference_indemnisation="ACCORD-ASS-002",
            )

    def test_destruction_assuree_courante_utilise_414_754(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_indemnite_assurance, comptabiliser_sortie

        fiche = self.fiche()
        sortie = comptabiliser_sortie(
            fiche, SortieImmobilisation.REBUT_ASSURE, datetime.date(2026, 1, 1),
            self.journal, self.compte_654, mode_comptable=SortieImmobilisation.COURANTE,
            motif="Destruction assurée", reference_document="PV-SIN-COURANT",
        )
        sortie = comptabiliser_indemnite_assurance(
            sortie, datetime.date(2026, 1, 10), Decimal("45000"),
            self.compte_754, self.compte_414, self.journal,
            tiers_assureur=self.assureur, reference_indemnisation="ACCORD-ASS-COURANT",
        )
        ligne = LigneEcriture.objects.get(
            ecriture=sortie.ecriture_indemnite, compte=self.compte_414,
        )
        self.assertEqual(ligne.debit, Decimal("45000"))
        self.assertEqual(ligne.tiers, self.assureur)
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=sortie.ecriture_indemnite, compte=self.compte_754).credit,
            Decimal("45000"),
        )

    def test_ecran_destruction_assuree_comptabilise_indemnite_apres_sortie(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import SortieImmobilisation

        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-assurance", "assurance@example.com", "x",
        ))
        fiche = self.fiche()
        sortie_url = reverse("garage:immobilisation_sortie", args=[fiche.pk])
        self.client.post(sortie_url, {
            "type_sortie": SortieImmobilisation.REBUT_ASSURE,
            "mode_comptable": SortieImmobilisation.HAO,
            "date_sortie": "2026-01-01",
            "journal_sortie": self.journal.pk,
            "compte_valeur_sortie": self.compte_81.pk,
            "reference_document": "PV-SIN-UI",
            "motif": "Destruction totale assurée",
        })
        sortie = SortieImmobilisation.objects.get(immobilisation=fiche)
        self.assertIsNotNone(sortie.ecriture_sortie_id)
        detail_url = reverse("garage:immobilisation_detail", args=[fiche.pk])
        self.assertContains(self.client.get(detail_url), "Indemnité d'assurance à comptabiliser")
        response = self.client.post(
            reverse("garage:immobilisation_indemnite_assurance", args=[fiche.pk]),
            {
                "date_indemnisation": "2026-01-15",
                "montant_indemnite": "60000",
                "reference_indemnisation": "ACCORD-ASS-UI",
                "compte_produit_indemnite": self.compte_82.pk,
                "compte_contrepartie_indemnite": self.compte_485.pk,
                "tiers_assureur": self.assureur.pk,
                "journal_indemnite": self.journal.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        sortie.refresh_from_db()
        self.assertIsNotNone(sortie.ecriture_indemnite_id)
        self.assertEqual(sortie.montant_indemnite, Decimal("60000"))

    def test_sortie_refusee_si_amortissement_non_arrete_a_la_veille(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_sortie

        fiche = self.fiche()
        with self.assertRaisesMessage(ValidationError, "jusqu'au 31/01/2026"):
            comptabiliser_sortie(
                fiche, SortieImmobilisation.CESSION, datetime.date(2026, 2, 1),
                self.journal, self.compte_81, mode_comptable=SortieImmobilisation.HAO,
                prix_cession=Decimal("100000"), compte_produit_cession=self.compte_82,
                compte_contrepartie=self.compte_485, tiers=self.acquereur,
                journal_vente=self.journal_vente, reference_document="FACT-CES-002",
            )
        self.assertFalse(SortieImmobilisation.objects.filter(immobilisation=fiche).exists())
        self.assertFalse(LigneEcriture.objects.filter(ecriture__origine__startswith=f"SC:{fiche.uid.hex}").exists())

    def test_sortie_atomique_annule_la_facture_si_le_journal_od_est_cloture(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_sortie

        fiche = self.fiche()
        self.journal.cloture_au = datetime.date(2026, 1, 1)
        self.journal.save(update_fields=["cloture_au"])
        with self.assertRaises(ValidationError):
            comptabiliser_sortie(
                fiche, SortieImmobilisation.CESSION, datetime.date(2026, 1, 1),
                self.journal, self.compte_81, mode_comptable=SortieImmobilisation.HAO,
                prix_cession=Decimal("100000"), compte_produit_cession=self.compte_82,
                compte_contrepartie=self.compte_485, tiers=self.acquereur,
                journal_vente=self.journal_vente, reference_document="FACT-CES-ROLLBACK",
            )
        self.assertFalse(SortieImmobilisation.objects.filter(immobilisation=fiche).exists())
        self.assertFalse(LigneEcriture.objects.filter(ecriture__origine__startswith=f"SC:{fiche.uid.hex}").exists())
        self.assertFalse(LigneEcriture.objects.filter(ecriture__origine__startswith=f"SO:{fiche.uid.hex}").exists())

    def test_ecran_sortie_propose_les_comptes_et_enregistre_un_rebut(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import SortieImmobilisation

        self.client.force_login(get_user_model().objects.create_superuser("admin-sortie", "sortie@example.com", "x"))
        fiche = self.fiche()
        url = reverse("garage:immobilisation_detail", args=[fiche.pk])
        reponse = self.client.get(url)
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, "Cession ou mise au rebut")
        self.assertContains(reponse, "654")
        reponse = self.client.post(reverse("garage:immobilisation_sortie", args=[fiche.pk]), {
            "type_sortie": SortieImmobilisation.REBUT,
            "mode_comptable": SortieImmobilisation.HAO,
            "date_sortie": "2026-01-01",
            "journal_sortie": self.journal.pk,
            "compte_valeur_sortie": self.compte_81.pk,
            "motif": "PV-REBUT-UI",
        })
        self.assertEqual(reponse.status_code, 302)
        self.assertTrue(SortieImmobilisation.objects.filter(immobilisation=fiche).exists())
        self.assertEqual(self.client.get(url).status_code, 200)


    def test_cession_courante_a_credit_utilise_414_et_tiers(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_sortie

        fiche = self.fiche()
        sortie = comptabiliser_sortie(
            fiche, SortieImmobilisation.CESSION, datetime.date(2026, 1, 1),
            self.journal, self.compte_654, mode_comptable=SortieImmobilisation.COURANTE,
            prix_cession=Decimal("90000"), compte_produit_cession=self.compte_754,
            compte_contrepartie=self.compte_414, tiers=self.acquereur_courant,
            journal_vente=self.journal_vente, reference_document="FACT-CES-414",
        )
        ligne = LigneEcriture.objects.get(ecriture=sortie.ecriture_vente, compte=self.compte_414)
        self.assertEqual(ligne.debit, Decimal("90000"))
        self.assertEqual(ligne.tiers, self.acquereur_courant)
        self.assertEqual(sortie.ecriture_vente.total_debit, sortie.ecriture_vente.total_credit)


    def test_cession_differee_facture_puis_dotations_et_sortie_a_fin_exercice(self):
        from .models_magasin import (
            SortieImmobilisation, comptabiliser_decomptabilisation,
            comptabiliser_dotation, enregistrer_cession,
        )

        fiche = self.fiche()
        janvier = comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        sortie = enregistrer_cession(
            fiche, date_facture=datetime.date(2026, 2, 1), date_sortie=datetime.date(2026, 4, 1),
            journal_sortie=self.journal, compte_valeur_sortie=self.compte_81,
            mode_comptable=SortieImmobilisation.HAO, prix_cession=Decimal("100000"),
            compte_produit_cession=self.compte_82, compte_contrepartie=self.compte_485,
            tiers=self.acquereur, journal_vente=self.journal_vente,
            reference_document="FACT-CES-DIFFEREE",
        )
        self.assertEqual(sortie.ecriture_vente.date, datetime.date(2026, 2, 1))
        self.assertIsNone(sortie.ecriture_sortie_id)

        fevrier = comptabiliser_dotation(fiche, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        mars = comptabiliser_dotation(fiche, datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
        sortie = comptabiliser_decomptabilisation(sortie)
        self.assertEqual(sortie.ecriture_sortie.date, datetime.date(2026, 4, 1))
        self.assertEqual(
            sortie.amortissements_cumules,
            janvier.montant + fevrier.montant + mars.montant,
        )
        self.assertEqual(
            sortie.valeur_nette_comptable,
            fiche.valeur_origine - janvier.montant - fevrier.montant - mars.montant,
        )
        self.assertEqual(sortie.ecriture_sortie.total_debit, sortie.ecriture_sortie.total_credit)
        with self.assertRaisesMessage(ValidationError, "ne peut plus recevoir de dotation"):
            comptabiliser_dotation(fiche, datetime.date(2026, 4, 1), datetime.date(2026, 4, 30))

    def test_cession_differee_bloque_une_dotation_qui_depasse_la_date_de_sortie(self):
        from .models_magasin import SortieImmobilisation, comptabiliser_dotation, enregistrer_cession

        fiche = self.fiche()
        comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        sortie = enregistrer_cession(
            fiche, date_facture=datetime.date(2026, 2, 1), date_sortie=datetime.date(2026, 3, 1),
            journal_sortie=self.journal, compte_valeur_sortie=self.compte_81,
            mode_comptable=SortieImmobilisation.HAO, prix_cession=Decimal("100000"),
            compte_produit_cession=self.compte_82, compte_contrepartie=self.compte_485,
            tiers=self.acquereur, journal_vente=self.journal_vente,
            reference_document="FACT-CES-CUTOFF",
        )
        with self.assertRaisesMessage(ValidationError, "doit s'arrêter avant la sortie prévue"):
            comptabiliser_dotation(fiche, datetime.date(2026, 2, 1), datetime.date(2026, 3, 1))
        sortie.refresh_from_db()
        self.assertIsNone(sortie.ecriture_sortie_id)
        self.assertEqual(sortie.immobilisation.dotations.count(), 1)

    def test_cession_differee_garde_la_facture_si_le_journal_od_est_ferme(self):
        from .models_magasin import (
            SortieImmobilisation, comptabiliser_decomptabilisation,
            comptabiliser_dotation, enregistrer_cession,
        )

        fiche = self.fiche()
        comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        sortie = enregistrer_cession(
            fiche, date_facture=datetime.date(2026, 2, 1), date_sortie=datetime.date(2026, 4, 1),
            journal_sortie=self.journal, compte_valeur_sortie=self.compte_81,
            mode_comptable=SortieImmobilisation.HAO, prix_cession=Decimal("100000"),
            compte_produit_cession=self.compte_82, compte_contrepartie=self.compte_485,
            tiers=self.acquereur, journal_vente=self.journal_vente,
            reference_document="FACT-CES-OD-FERME",
        )
        comptabiliser_dotation(fiche, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28))
        comptabiliser_dotation(fiche, datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
        self.journal.cloture_au = datetime.date(2026, 4, 1)
        self.journal.save(update_fields=["cloture_au"])
        with self.assertRaises(ValidationError):
            comptabiliser_decomptabilisation(sortie)
        sortie.refresh_from_db()
        self.assertIsNotNone(sortie.ecriture_vente_id)
        self.assertIsNone(sortie.ecriture_sortie_id)
        self.assertTrue(LigneEcriture.objects.filter(ecriture=sortie.ecriture_vente).exists())
        self.assertFalse(LigneEcriture.objects.filter(ecriture__origine__startswith=f"SO:{fiche.uid.hex}").exists())

    def test_ecran_cession_differee_affiche_la_facture_et_attend_la_sortie_od(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import SortieImmobilisation

        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-cession-differee", "cession-differee@example.com", "x",
        ))
        fiche = self.fiche()
        reponse = self.client.post(reverse("garage:immobilisation_sortie", args=[fiche.pk]), {
            "type_sortie": SortieImmobilisation.CESSION,
            "mode_comptable": SortieImmobilisation.HAO,
            "date_facture": "2026-02-01",
            "date_sortie": "2026-04-01",
            "journal_sortie": self.journal.pk,
            "compte_valeur_sortie": self.compte_81.pk,
            "compte_produit_cession": self.compte_82.pk,
            "compte_contrepartie": self.compte_485.pk,
            "tiers": self.acquereur.pk,
            "journal_vente": self.journal_vente.pk,
            "reference_document": "FACT-CES-UI-DIFFEREE",
            "prix_cession": "100000",
            "montant_tva": "0",
        })
        self.assertEqual(reponse.status_code, 302)
        sortie = SortieImmobilisation.objects.get(immobilisation=fiche)
        self.assertIsNotNone(sortie.ecriture_vente_id)
        self.assertIsNone(sortie.ecriture_sortie_id)
        detail = self.client.get(reverse("garage:immobilisation_detail", args=[fiche.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Cession facturée — sortie en attente")
        self.assertContains(detail, "Comptabiliser la sortie OD")


    def test_depreciation_exploitation_et_reprise_sur_la_meme_date(self):
        from .models_magasin import comptabiliser_ajustement_depreciation, comptabiliser_dotation

        fiche = self.fiche()
        janvier = comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        valeur_comptable = fiche.valeur_origine - janvier.montant
        dotation = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("30000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Expertise fictive — perte de valeur",
        )
        self.assertEqual(dotation.mouvement, "DOTATION")
        self.assertEqual(dotation.montant, Decimal("30000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=dotation.ecriture, compte=self.compte_6914).debit, Decimal("30000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=dotation.ecriture, compte=self.compte_2945).credit, Decimal("30000"))
        self.assertEqual(dotation.ecriture.total_debit, dotation.ecriture.total_credit)
        reprise = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("10000"),
            self.compte_2945, self.compte_7914, self.journal,
            mode_comptable="EXPLOITATION", motif="Révision de l'expertise",
        )
        self.assertEqual(reprise.mouvement, "REPRISE")
        self.assertEqual(reprise.montant, Decimal("20000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=reprise.ecriture, compte=self.compte_7914).credit, Decimal("20000"))
        self.assertEqual(reprise.solde_apres, Decimal("10000"))
        self.assertEqual(fiche.depreciations_cumulees, Decimal("10000"))
        self.assertEqual(fiche.valeur_nette_comptable, valeur_comptable - Decimal("10000"))

    def test_depreciation_hao_utilise_853_et_reprise_863(self):
        from .models_magasin import comptabiliser_ajustement_depreciation, comptabiliser_dotation

        fiche = self.fiche()
        janvier = comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        valeur_comptable = fiche.valeur_origine - janvier.montant
        dotation = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("5000"),
            self.compte_2945, self.compte_853, self.journal,
            mode_comptable="HAO", motif="Sinistre exceptionnel fictif",
        )
        self.assertEqual(dotation.mouvement, "DOTATION")
        self.assertEqual(LigneEcriture.objects.get(ecriture=dotation.ecriture, compte=self.compte_853).debit, Decimal("5000"))
        reprise = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable,
            self.compte_2945, self.compte_863, self.journal,
            mode_comptable="HAO", motif="Disparition de la cause exceptionnelle",
        )
        self.assertEqual(reprise.mouvement, "REPRISE")
        self.assertEqual(reprise.montant, Decimal("5000"))
        self.assertEqual(LigneEcriture.objects.get(ecriture=reprise.ecriture, compte=self.compte_863).credit, Decimal("5000"))
        self.assertEqual(fiche.depreciations_cumulees, Decimal("0"))

    def test_depreciation_refuse_si_les_dotations_ne_vont_pas_jusqua_evaluation(self):
        from .models_magasin import comptabiliser_ajustement_depreciation

        fiche = self.fiche()
        with self.assertRaisesMessage(ValidationError, "Comptabilisez les dotations jusqu'au 31/01/2026"):
            comptabiliser_ajustement_depreciation(
                fiche, datetime.date(2026, 1, 31), Decimal("80000"),
                self.compte_2945, self.compte_6914, self.journal,
                mode_comptable="EXPLOITATION", motif="Évaluation sans dotation préalable",
            )
        self.assertFalse(fiche.ajustements_depreciation.exists())

    def test_sortie_refusee_tant_qu_une_depreciation_reste_au_compte_29(self):
        from .models_magasin import (
            SortieImmobilisation, comptabiliser_ajustement_depreciation,
            comptabiliser_dotation, comptabiliser_sortie,
        )

        fiche = self.fiche()
        janvier = comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        valeur_comptable = fiche.valeur_origine - janvier.montant
        comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("5000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Perte de valeur avant cession",
        )
        with self.assertRaisesMessage(ValidationError, "Reprenez les dépréciations du compte 29"):
            comptabiliser_sortie(
                fiche, SortieImmobilisation.CESSION, datetime.date(2026, 2, 1),
                self.journal, self.compte_81, mode_comptable=SortieImmobilisation.HAO,
                prix_cession=Decimal("100000"), compte_produit_cession=self.compte_82,
                compte_contrepartie=self.compte_485, tiers=self.acquereur,
                journal_vente=self.journal_vente, reference_document="FACT-CES-DEPRECIEE",
            )
        self.assertFalse(SortieImmobilisation.objects.filter(immobilisation=fiche).exists())

    def test_ecran_depreciation_affiche_et_comptabilise_un_ajustement(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import AjustementDepreciationImmobilisation, comptabiliser_dotation

        fiche = self.fiche()
        janvier = comptabiliser_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        valeur_comptable = fiche.valeur_origine - janvier.montant
        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-depreciation", "depreciation@example.com", "x",
        ))
        detail = self.client.get(reverse("garage:immobilisation_detail", args=[fiche.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Évaluer la dépréciation de l'immobilisation")
        reponse = self.client.post(reverse("garage:immobilisation_depreciation", args=[fiche.pk]), {
            "date_evaluation": "2026-01-31",
            "valeur_actuelle": str(valeur_comptable - Decimal("7000")),
            "mode_comptable": "EXPLOITATION",
            "compte_depreciation": self.compte_2945.pk,
            "compte_resultat": self.compte_6914.pk,
            "journal": self.journal.pk,
            "motif": "Expertise de recette",
        })
        self.assertEqual(reponse.status_code, 302)
        self.assertEqual(AjustementDepreciationImmobilisation.objects.filter(immobilisation=fiche).count(), 1)

    def test_reprise_depreciation_a_date_sortie_apres_dotations_de_veille(self):
        from .models_magasin import (
            SortieImmobilisation, comptabiliser_ajustement_depreciation,
            comptabiliser_decomptabilisation, comptabiliser_dotation, enregistrer_cession,
        )

        fiche = self.fiche()
        janvier = comptabiliser_dotation(
            fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
        )
        valeur_comptable = fiche.valeur_origine - janvier.montant
        sortie = enregistrer_cession(
            fiche, datetime.date(2026, 1, 31), datetime.date(2026, 2, 1),
            self.journal, self.compte_81, mode_comptable=SortieImmobilisation.HAO,
            prix_cession=Decimal("100000"), compte_produit_cession=self.compte_82,
            compte_contrepartie=self.compte_485, tiers=self.acquereur,
            journal_vente=self.journal_vente, reference_document="FACT-SORTIE-DEPRECIEE",
        )

        dotation_depreciation = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("5000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Perte de valeur avant cession",
        )
        self.assertEqual(dotation_depreciation.montant, Decimal("5000"))

        reprise = comptabiliser_ajustement_depreciation(
            fiche, sortie.date_sortie, valeur_comptable,
            self.compte_2945, self.compte_7914, self.journal,
            mode_comptable="EXPLOITATION", motif="Reprise à la sortie du patrimoine",
        )
        self.assertEqual(reprise.date_evaluation, sortie.date_sortie)
        self.assertEqual(reprise.mouvement, "REPRISE")
        self.assertEqual(reprise.montant, Decimal("5000"))
        self.assertEqual(reprise.solde_apres, Decimal("0"))
        self.assertEqual(fiche.depreciations_cumulees, Decimal("0"))

        sortie = comptabiliser_decomptabilisation(sortie)
        self.assertIsNotNone(sortie.ecriture_vente_id)
        self.assertIsNotNone(sortie.ecriture_sortie_id)
        self.assertEqual(sortie.ecriture_sortie.total_debit, sortie.ecriture_sortie.total_credit)
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=reprise.ecriture, compte=self.compte_7914).credit,
            Decimal("5000"),
        )


    def test_dotation_future_reduite_apres_depreciation(self):
        from .models_magasin import comptabiliser_ajustement_depreciation, comptabiliser_dotation

        fiche = self.fiche()
        janvier = comptabiliser_dotation(
            fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
        )
        valeur_comptable = fiche.valeur_origine - janvier.montant
        ajustement = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("30000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Dépréciation avant dotations futures",
        )
        self.assertEqual(ajustement.solde_apres, Decimal("30000"))

        fevrier = comptabiliser_dotation(
            fiche, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28),
        )
        # VNC après dépréciation : 79 808 FCFA à répartir sur 334 jours restants.
        self.assertEqual(fevrier.montant, Decimal("6690"))
        reste = comptabiliser_dotation(
            fiche, datetime.date(2026, 3, 1), datetime.date(2026, 12, 31),
        )
        self.assertEqual(fevrier.montant + reste.montant, Decimal("79808"))
        fiche.refresh_from_db()
        self.assertEqual(fiche.valeur_nette_comptable, Decimal("0"))

    def test_reprise_partielle_augmente_la_base_des_dotations_futures(self):
        from .models_magasin import comptabiliser_ajustement_depreciation, comptabiliser_dotation

        fiche = self.fiche()
        janvier = comptabiliser_dotation(
            fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
        )
        valeur_comptable = fiche.valeur_origine - janvier.montant
        dotation = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("30000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Dépréciation avant reprise partielle",
        )
        reprise = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("10000"),
            self.compte_2945, self.compte_7914, self.journal,
            mode_comptable="EXPLOITATION", motif="Reprise partielle de dépréciation",
        )
        self.assertEqual(dotation.solde_apres, Decimal("30000"))
        self.assertEqual(reprise.mouvement, "REPRISE")
        self.assertEqual(reprise.montant, Decimal("20000"))
        self.assertEqual(reprise.solde_apres, Decimal("10000"))

        fevrier = comptabiliser_dotation(
            fiche, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28),
        )
        # Après reprise partielle, 99 808 FCFA restent à amortir sur 334 jours.
        self.assertEqual(fevrier.montant, Decimal("8367"))
        self.assertGreater(fevrier.montant, Decimal("6690"))
        reste = comptabiliser_dotation(
            fiche, datetime.date(2026, 3, 1), datetime.date(2026, 12, 31),
        )
        self.assertEqual(fevrier.montant + reste.montant, Decimal("99808"))
        fiche.refresh_from_db()
        self.assertEqual(fiche.valeur_nette_comptable, Decimal("0"))


    def test_reprise_depreciation_plafonnee_a_la_vnc_du_plan_initial(self):
        from .models_magasin import (
            _cumul_initial_sans_depreciation, comptabiliser_ajustement_depreciation,
            comptabiliser_dotation,
        )

        fiche = self.fiche()
        janvier = comptabiliser_dotation(
            fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
        )
        valeur_comptable = fiche.valeur_origine - janvier.montant
        comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 1, 31), valeur_comptable - Decimal("30000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Dépréciation initiale avant reprise plafonnée",
        )
        fevrier_juin = comptabiliser_dotation(
            fiche, datetime.date(2026, 2, 1), datetime.date(2026, 6, 30),
        )

        plafond = fiche.valeur_origine - _cumul_initial_sans_depreciation(
            fiche, datetime.date(2026, 7, 1),
        )
        self.assertEqual(plafond, Decimal("60493"))
        reprise = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 6, 30), plafond + Decimal("10000"),
            self.compte_2945, self.compte_7914, self.journal,
            mode_comptable="EXPLOITATION", motif="Hausse de valeur plafonnée au plan initial",
        )

        # La valeur actuelle dépasse le plan historique : seule la reprise
        # ramenant la VNC à 60 493 FCFA est autorisée.
        self.assertEqual(reprise.mouvement, "REPRISE")
        self.assertEqual(reprise.montant, Decimal("16527"))
        self.assertEqual(reprise.solde_apres, Decimal("13473"))
        self.assertEqual(fiche.valeur_nette_comptable, plafond)

        juillet = comptabiliser_dotation(
            fiche, datetime.date(2026, 7, 1), datetime.date(2026, 7, 31),
        )
        self.assertEqual(juillet.montant, Decimal("10192"))
        self.assertEqual(
            janvier.montant + fevrier_juin.montant + juillet.montant,
            Decimal("56226"),
        )



    def test_softy_annuites_conformes_au_guide_syscohada_application_13(self):
        from .models_magasin import calculer_dotation

        fiche = self.fiche(
            valeur_origine=Decimal("550000"),
            valeur_residuelle=Decimal("50000"),
            duree_mois=60,
            mode_amortissement="SOFTY",
        )
        periodes = [
            (datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)),
            (datetime.date(2027, 1, 1), datetime.date(2027, 12, 31)),
            (datetime.date(2028, 1, 1), datetime.date(2028, 12, 31)),
            (datetime.date(2029, 1, 1), datetime.date(2029, 12, 31)),
            (datetime.date(2030, 1, 1), datetime.date(2030, 12, 31)),
        ]
        montants = [calculer_dotation(fiche, debut, fin) for debut, fin in periodes]
        self.assertEqual(
            montants,
            [
                Decimal("166667"), Decimal("133333"), Decimal("100000"),
                Decimal("66667"), Decimal("33333"),
            ],
        )
        self.assertEqual(sum(montants, Decimal("0")), Decimal("500000"))

    def test_softy_dotations_mensuelles_totalisent_exactement_l_annuite(self):
        from .models_magasin import ajouter_mois, calculer_dotation

        fiche = self.fiche(
            valeur_origine=Decimal("550000"),
            valeur_residuelle=Decimal("50000"),
            duree_mois=60,
            mode_amortissement="SOFTY",
        )
        debut = datetime.date(2026, 1, 1)
        montants = []
        for _ in range(12):
            fin_exclusive = ajouter_mois(debut, 1)
            montants.append(calculer_dotation(fiche, debut, fin_exclusive - datetime.timedelta(days=1)))
            debut = fin_exclusive
        self.assertEqual(sum(montants, Decimal("0")), Decimal("166667"))

    def test_softy_recalcule_apres_depreciation_et_plafonne_la_reprise(self):
        from .models_magasin import (
            comptabiliser_ajustement_depreciation, comptabiliser_dotation,
        )

        fiche = self.fiche(
            valeur_origine=Decimal("550000"),
            valeur_residuelle=Decimal("50000"),
            duree_mois=60,
            mode_amortissement="SOFTY",
        )
        premier_semestre = comptabiliser_dotation(
            fiche, datetime.date(2026, 1, 1), datetime.date(2026, 6, 30),
        )
        self.assertEqual(premier_semestre.montant, Decimal("82648"))
        depreciation = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 6, 30), Decimal("300000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Dépréciation SOFTY de recette",
        )
        self.assertEqual(depreciation.montant, Decimal("167352"))

        apres_depreciation = comptabiliser_dotation(
            fiche, datetime.date(2026, 7, 1), datetime.date(2026, 11, 28),
        )
        self.assertEqual(apres_depreciation.montant, Decimal("41302"))

        # La valeur actuelle dépasse la VNC du plan initial : la reprise est
        # limitée à la VNC historique, sans effacer toute la dépréciation.
        reprise = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 11, 28), Decimal("500000"),
            self.compte_2945, self.compte_7914, self.journal,
            mode_comptable="EXPLOITATION", motif="Reprise SOFTY plafonnée au plan initial",
        )
        self.assertEqual(reprise.mouvement, "REPRISE")
        self.assertEqual(reprise.montant, Decimal("139704"))
        self.assertEqual(reprise.solde_apres, Decimal("27648"))

        from .models_magasin import calculer_dotation
        reste_annee = calculer_dotation(
            fiche, datetime.date(2026, 11, 29), datetime.date(2026, 12, 31),
        )
        self.assertEqual(reste_annee, Decimal("15069"))

    def test_softy_refuse_une_duree_non_entierement_en_annees(self):
        with self.assertRaisesMessage(ValidationError, "multiple de 12 mois"):
            self.fiche(duree_mois=30, mode_amortissement="SOFTY")

    def test_ecran_configure_et_fige_le_mode_softy_apres_premiere_dotation(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import comptabiliser_dotation

        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-softy", "softy@example.com", "x",
        ))
        fiche = self.fiche(duree_mois=60)
        creation = self.client.get(reverse("garage:immobilisation_creer"))
        self.assertEqual(creation.status_code, 200)
        self.assertContains(creation, "SOFTY")

        url = reverse("garage:immobilisation_detail", args=[fiche.pk])
        configuration = {
            "date_mise_en_service": "2026-01-01",
            "valeur_residuelle": "0",
            "duree_mois": "60",
            "mode_amortissement": "SOFTY",
            "compte_amortissement": self.compte_amort.pk,
            "compte_dotation": self.compte_dotation.pk,
            "journal": self.journal.pk,
            "vehicule": "",
            "reference_serie": "",
            "emplacement": "",
        }
        reponse = self.client.post(
            reverse("garage:immobilisation_configurer", args=[fiche.pk]), configuration,
        )
        self.assertEqual(reponse.status_code, 302)
        fiche.refresh_from_db()
        self.assertEqual(fiche.mode_amortissement, "SOFTY")
        self.assertContains(self.client.get(url), "Dégressif à taux décroissant")

        comptabiliser_dotation(
            fiche, datetime.date(2026, 1, 1), datetime.date(2026, 6, 30),
        )
        configuration["mode_amortissement"] = "LINEAIRE"
        self.client.post(reverse("garage:immobilisation_configurer", args=[fiche.pk]), configuration)
        fiche.refresh_from_db()
        self.assertEqual(fiche.mode_amortissement, "SOFTY")


    def test_unites_oeuvre_application_14_sans_prorata(self):
        from .models_magasin import comptabiliser_dotation

        fiche = self.fiche(
            valeur_origine=Decimal("550000"),
            valeur_residuelle=Decimal("50000"),
            duree_mois=60,
            mode_amortissement="UNITE_OEUVRE",
            unite_oeuvre_libelle="unités produites",
            unites_oeuvre_prevues=Decimal("750000"),
        )
        periodes = [
            (datetime.date(2026, 1, 1), datetime.date(2026, 1, 31), Decimal("150000"), Decimal("100000")),
            (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28), Decimal("250000"), Decimal("166667")),
            (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), Decimal("250000"), Decimal("166667")),
            (datetime.date(2026, 4, 1), datetime.date(2026, 4, 30), Decimal("50000"), Decimal("33333")),
            (datetime.date(2026, 5, 1), datetime.date(2026, 5, 31), Decimal("50000"), Decimal("33333")),
        ]
        montants = []
        for debut, fin, unites, attendu in periodes:
            dotation = comptabiliser_dotation(
                fiche, debut, fin, unites_oeuvre_consommees=unites,
            )
            self.assertEqual(dotation.unites_oeuvre_consommees, unites)
            self.assertEqual(dotation.montant, attendu)
            montants.append(dotation.montant)
        self.assertEqual(sum(montants, Decimal("0")), Decimal("500000"))
        self.assertEqual(fiche.unites_oeuvre_cumulees, Decimal("750000"))
        self.assertEqual(fiche.unites_oeuvre_restantes, Decimal("0"))

    def test_unites_oeuvre_refuse_configuration_incomplete_absence_et_depassement(self):
        from .models_magasin import calculer_dotation, comptabiliser_dotation

        with self.assertRaisesMessage(ValidationError, "libellé de l'unité d'œuvre"):
            self.fiche(
                mode_amortissement="UNITE_OEUVRE",
                unites_oeuvre_prevues=Decimal("750000"),
            )
        fiche = self.fiche(
            mode_amortissement="UNITE_OEUVRE",
            unite_oeuvre_libelle="km",
            unites_oeuvre_prevues=Decimal("750000"),
        )
        with self.assertRaisesMessage(ValidationError, "Indiquez les unités d'œuvre consommées"):
            calculer_dotation(fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        with self.assertRaisesMessage(ValidationError, "dépassent le total prévu"):
            comptabiliser_dotation(
                fiche, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
                unites_oeuvre_consommees=Decimal("750001"),
            )

    def test_unites_oeuvre_recalcule_apres_depreciation_et_reprise(self):
        from .models_magasin import (
            comptabiliser_ajustement_depreciation, comptabiliser_dotation,
        )

        fiche = self.fiche(
            valeur_origine=Decimal("550000"),
            valeur_residuelle=Decimal("50000"),
            duree_mois=60,
            mode_amortissement="UNITE_OEUVRE",
            unite_oeuvre_libelle="km",
            unites_oeuvre_prevues=Decimal("750000"),
        )
        premiere = comptabiliser_dotation(
            fiche, datetime.date(2026, 1, 1), datetime.date(2026, 6, 30),
            unites_oeuvre_consommees=Decimal("150000"),
        )
        self.assertEqual(premiere.montant, Decimal("100000"))
        depreciation = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 6, 30), Decimal("300000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION", motif="Dépréciation unités d'œuvre",
        )
        self.assertEqual(depreciation.montant, Decimal("150000"))
        seconde = comptabiliser_dotation(
            fiche, datetime.date(2026, 7, 1), datetime.date(2026, 11, 28),
            unites_oeuvre_consommees=Decimal("250000"),
        )
        self.assertEqual(seconde.montant, Decimal("104167"))
        reprise = comptabiliser_ajustement_depreciation(
            fiche, datetime.date(2026, 11, 28), Decimal("300000"),
            self.compte_2945, self.compte_7914, self.journal,
            mode_comptable="EXPLOITATION", motif="Reprise unités d'œuvre plafonnée",
        )
        self.assertEqual(reprise.mouvement, "REPRISE")
        # La reprise est plafonnée à la VNC du plan initial après 400 000 unités
        # consommées ; les dotations réellement réduites après dépréciation
        # laissent un solde 29 de 62 500 FCFA.
        self.assertEqual(reprise.montant, Decimal("87500"))
        self.assertEqual(reprise.solde_apres, Decimal("62500"))
        from .models_magasin import calculer_dotation
        troisieme = calculer_dotation(
            fiche, datetime.date(2026, 11, 29), datetime.date(2026, 12, 31),
            unites_oeuvre_consommees=Decimal("250000"),
        )
        self.assertEqual(troisieme, Decimal("166666"))

    def test_ecran_unites_oeuvre_configure_fige_et_comptabilise(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import DotationAmortissement

        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-unites", "unites@example.com", "x",
        ))
        fiche = self.fiche()
        creation = self.client.get(reverse("garage:immobilisation_creer"))
        self.assertEqual(creation.status_code, 200)
        self.assertContains(creation, "Unités d'œuvre")

        url = reverse("garage:immobilisation_detail", args=[fiche.pk])
        configuration = {
            "date_mise_en_service": "2026-01-01",
            "valeur_residuelle": "0",
            "duree_mois": "60",
            "mode_amortissement": "UNITE_OEUVRE",
            "unite_oeuvre_libelle": "km",
            "unites_oeuvre_prevues": "750000",
            "compte_amortissement": self.compte_amort.pk,
            "compte_dotation": self.compte_dotation.pk,
            "journal": self.journal.pk,
            "vehicule": "",
            "reference_serie": "",
            "emplacement": "",
        }
        reponse = self.client.post(
            reverse("garage:immobilisation_configurer", args=[fiche.pk]), configuration,
        )
        self.assertEqual(reponse.status_code, 302)
        fiche.refresh_from_db()
        self.assertEqual(fiche.mode_amortissement, "UNITE_OEUVRE")
        self.assertEqual(fiche.unites_oeuvre_prevues, Decimal("750000"))
        detail = self.client.get(url)
        self.assertContains(detail, 'name="unites_oeuvre_consommees"')
        self.assertContains(detail, "Aucun prorata temporis")
        self.client.post(reverse("garage:immobilisation_dotation", args=[fiche.pk]), {
            "date_debut": "2026-01-01",
            "date_fin": "2026-06-30",
            "unites_oeuvre_consommees": "150000",
        })
        dotation = DotationAmortissement.objects.get(immobilisation=fiche)
        self.assertEqual(dotation.unites_oeuvre_consommees, Decimal("150000"))
        configuration["mode_amortissement"] = "LINEAIRE"
        configuration["unite_oeuvre_libelle"] = ""
        configuration["unites_oeuvre_prevues"] = ""
        self.client.post(reverse("garage:immobilisation_configurer", args=[fiche.pk]), configuration)
        fiche.refresh_from_db()
        self.assertEqual(fiche.mode_amortissement, "UNITE_OEUVRE")


    def _creer_echange(self, **surcharges):
        from apps.comptabilite.models import Compte
        from .models_magasin import comptabiliser_echange_immobilisation

        def compte(numero, intitule):
            objet, _ = Compte.objects.get_or_create(numero=numero, defaults={"intitule": intitule})
            if not objet.actif:
                objet.actif = True
                objet.save(update_fields=["actif"])
            return objet

        ancienne = surcharges.pop("immobilisation_ancienne", None) or self.fiche()
        mode = surcharges.get("mode_comptable", "HAO")
        date_facture = surcharges.get("date_facture", datetime.date(2026, 1, 1))
        date_sortie = surcharges.get("date_sortie", date_facture)
        prix_reprise = Decimal(str(surcharges.get("prix_reprise_ht", "100000")))
        tva_reprise = Decimal(str(surcharges.get("montant_tva_reprise", "0")))
        valeur_nouvelle = Decimal(str(surcharges.get("valeur_nouvelle", "130000")))
        tva_achat = Decimal(str(surcharges.get("montant_tva_achat", "0")))
        soulte = valeur_nouvelle + tva_achat - prix_reprise - tva_reprise

        compte_481 = compte("481000", "Fournisseurs d'investissements")
        compte_445 = compte("445620", "TVA récupérable sur immobilisations")
        journal_achat = Journal.objects.filter(type_journal=Journal.TYPE_ACHAT).first()
        if journal_achat is None:
            journal_achat = Journal.objects.create(
                code="AC-IMM", intitule="Achats immobilisations", type_journal=Journal.TYPE_ACHAT,
            )
        caisse = Journal.objects.filter(
            type_journal=Journal.TYPE_TRESORERIE, compte_tresorerie__isnull=False,
        ).first()
        if soulte and caisse is None:
            raise AssertionError("Le jeu de données ERP doit fournir un journal de trésorerie.")

        prefixe_valeur, prefixe_produit, prefixe_creance = (
            ("81", "82", "485") if mode == "HAO" else ("654", "754", "414")
        )
        valeurs = {
            "immobilisation_ancienne": ancienne,
            "date_facture": date_facture,
            "date_sortie": date_sortie,
            "mode_comptable": mode,
            "prix_reprise_ht": prix_reprise,
            "montant_tva_reprise": tva_reprise,
            "compte_valeur_sortie": self.compte_81 if mode == "HAO" else self.compte_654,
            "compte_produit_cession": self.compte_82 if mode == "HAO" else self.compte_754,
            "compte_contrepartie": self.compte_485 if mode == "HAO" else self.compte_414,
            "compte_tva_cession": self.compte_tva_cession if tva_reprise else None,
            "tiers_acquereur": self.acquereur if mode == "HAO" else self.acquereur_courant,
            "journal_vente": self.journal_vente,
            "journal_sortie": self.journal,
            "reference_reprise": "ACTE-REPRISE-001",
            "designation_nouvelle": "Autocar de remplacement",
            "valeur_nouvelle": valeur_nouvelle,
            "compte_immobilisation_nouvelle": self.compte_immo,
            "fournisseur": self.fournisseur,
            "compte_481": compte_481,
            "journal_achat": journal_achat,
            "reference_facture_nouvelle": "FACT-NOUVEAU-001",
            "date_reglement": surcharges.get("date_reglement", date_facture),
            "journal_reglement": surcharges.get("journal_reglement", caisse if soulte else self.journal),
            "reference_reglement": "REGLEMENT-ECHANGE-001",
            "montant_tva_achat": tva_achat,
            "compte_tva_achat": compte_445 if tva_achat else None,
            "date_mise_en_service": surcharges.get("date_mise_en_service", date_facture),
            "valeur_residuelle": Decimal("0"),
            "duree_mois": 60,
            "mode_amortissement": "LINEAIRE",
            "compte_amortissement": self.compte_amort,
            "compte_dotation": self.compte_dotation,
            "journal_amortissement": self.journal,
            "reference_serie": "SERIE-NOUVELLE",
            "emplacement": "Parc véhicules",
            "motif": "Renouvellement du parc",
            "utilisateur": None,
        }
        valeurs.update(surcharges)
        valeurs.setdefault("date_reglement", date_facture)
        return comptabiliser_echange_immobilisation(**valeurs)

    def test_echange_hao_avec_tva_cree_trois_ecritures_equilibrees_et_liees(self):
        from .models_magasin import EchangeImmobilisation

        echange = self._creer_echange(
            prix_reprise_ht=Decimal("100000"), montant_tva_reprise=Decimal("19000"),
            valeur_nouvelle=Decimal("150000"), montant_tva_achat=Decimal("28500"),
        )
        self.assertEqual(echange.soulte_ttc, Decimal("59500"))
        self.assertEqual(EchangeImmobilisation.objects.count(), 1)
        self.assertEqual(echange.ancienne_sortie.ecriture_vente.total_debit, Decimal("119000"))
        self.assertEqual(echange.ancienne_sortie.ecriture_sortie.total_debit, Decimal("120000"))
        self.assertEqual(echange.ecriture_acquisition.total_debit, Decimal("178500"))
        self.assertEqual(echange.ecriture_acquisition.total_credit, Decimal("178500"))
        self.assertEqual(echange.ecriture_reglement.total_debit, Decimal("178500"))
        self.assertEqual(echange.ecriture_reglement.total_credit, Decimal("178500"))
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=echange.ecriture_acquisition, compte__numero="481000").credit,
            Decimal("178500"),
        )
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=echange.ecriture_reglement, compte__numero="485000").credit,
            Decimal("119000"),
        )
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=echange.ecriture_reglement, compte__numero__startswith="5").credit,
            Decimal("59500"),
        )
        self.assertEqual(echange.immobilisation_nouvelle.ecriture_acquisition, echange.ecriture_acquisition)
        self.assertEqual(echange.ancienne_sortie.echange, echange)

    def test_echange_avec_soulte_a_recevoir_debite_la_tresorerie(self):
        echange = self._creer_echange(prix_reprise_ht=Decimal("100000"), valeur_nouvelle=Decimal("90000"))
        self.assertEqual(echange.soulte_ttc, Decimal("-10000"))
        ligne = LigneEcriture.objects.get(
            ecriture=echange.ecriture_reglement, compte=echange.journal_reglement.compte_tresorerie,
        )
        self.assertEqual(ligne.debit, Decimal("10000"))
        self.assertEqual(ligne.credit, Decimal("0"))
        self.assertEqual(echange.ecriture_reglement.total_debit, echange.ecriture_reglement.total_credit)

    def test_echange_sans_soulte_compense_481_et_485_sans_tresorerie(self):
        echange = self._creer_echange(valeur_nouvelle=Decimal("100000"))
        self.assertEqual(echange.soulte_ttc, Decimal("0"))
        self.assertEqual(echange.journal_reglement.type_journal, Journal.TYPE_OD)
        self.assertFalse(LigneEcriture.objects.filter(
            ecriture=echange.ecriture_reglement, compte__numero__startswith="5",
        ).exists())
        self.assertEqual(echange.ecriture_reglement.total_debit, echange.ecriture_reglement.total_credit)

    def test_echange_differe_la_sortie_od_et_conserve_la_date_de_facture(self):
        from .models_magasin import SortieImmobilisation

        echange = self._creer_echange(
            date_facture=datetime.date(2026, 1, 1),
            date_sortie=datetime.date(2026, 3, 31),
            date_reglement=datetime.date(2026, 1, 15),
        )
        sortie = SortieImmobilisation.objects.get(immobilisation=echange.ancienne_sortie.immobilisation)
        self.assertTrue(sortie.ecriture_vente_id)
        self.assertFalse(sortie.ecriture_sortie_id)
        self.assertEqual(sortie.date_facture, datetime.date(2026, 1, 1))
        self.assertEqual(sortie.date_sortie, datetime.date(2026, 3, 31))
        self.assertEqual(echange.immobilisation_nouvelle.date_acquisition, datetime.date(2026, 1, 1))
        self.assertEqual(echange.ecriture_reglement.date, datetime.date(2026, 1, 15))

    def test_echange_annule_integralement_si_le_journal_achat_est_cloture(self):
        from .models_magasin import EchangeImmobilisation, SortieImmobilisation

        ancienne = self.fiche()
        journal_achat = Journal.objects.filter(type_journal=Journal.TYPE_ACHAT).first()
        if journal_achat is None:
            journal_achat = Journal.objects.create(
                code="AC-IMM", intitule="Achats immobilisations", type_journal=Journal.TYPE_ACHAT,
            )
        journal_achat.cloture_au = datetime.date(2026, 1, 1)
        journal_achat.save(update_fields=["cloture_au"])
        nombre_fiches = __import__("apps.garage.models_magasin", fromlist=["Immobilisation"]).Immobilisation.objects.count()
        nombre_ecritures = LigneEcriture.objects.count()
        with self.assertRaises(ValidationError):
            self._creer_echange(immobilisation_ancienne=ancienne)
        self.assertEqual(
            __import__("apps.garage.models_magasin", fromlist=["Immobilisation"]).Immobilisation.objects.count(),
            nombre_fiches,
        )
        self.assertEqual(LigneEcriture.objects.count(), nombre_ecritures)
        self.assertFalse(SortieImmobilisation.objects.filter(immobilisation=ancienne).exists())
        self.assertEqual(EchangeImmobilisation.objects.count(), 0)

    def test_ecran_echange_comptabilise_et_retrace_les_deux_actifs(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import EchangeImmobilisation, Immobilisation, comptabiliser_dotation

        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-echange", "echange@example.com", "x",
        ))
        ancienne = self.fiche()
        # La sortie au 01/02 exige que la dotation de janvier soit déjà comptabilisée.
        comptabiliser_dotation(ancienne, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        url = reverse("garage:immobilisation_echange", args=[ancienne.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Échange d'immobilisations")
        compte_481, _ = __import__("apps.comptabilite.models", fromlist=["Compte"]).Compte.objects.get_or_create(
            numero="481000", defaults={"intitule": "Fournisseurs d'investissements"},
        )
        caisse = Journal.objects.filter(
            type_journal=Journal.TYPE_TRESORERIE, compte_tresorerie__isnull=False,
        ).first()
        journal_achat = Journal.objects.filter(type_journal=Journal.TYPE_ACHAT).first()
        response = self.client.post(url, {
            "date_facture": "2026-02-01", "date_sortie": "2026-02-01",
            "mode_comptable": "HAO", "prix_reprise_ht": "100000", "montant_tva_reprise": "0",
            "compte_valeur_sortie": self.compte_81.pk, "compte_produit_cession": self.compte_82.pk,
            "compte_contrepartie": self.compte_485.pk, "tiers_acquereur": self.acquereur.pk,
            "journal_vente": self.journal_vente.pk, "journal_sortie": self.journal.pk,
            "reference_reprise": "ACTE-REPRISE-UI", "designation_nouvelle": "Autocar UI",
            "valeur_nouvelle": "130000", "compte_immobilisation_nouvelle": self.compte_immo.pk,
            "fournisseur": self.fournisseur.pk, "compte_481": compte_481.pk,
            "journal_achat": journal_achat.pk, "reference_facture_nouvelle": "FACT-UI",
            "date_reglement": "2026-02-01", "journal_reglement": caisse.pk,
            "reference_reglement": "REG-UI", "montant_tva_achat": "0",
            "date_mise_en_service": "2026-02-01", "valeur_residuelle": "0", "duree_mois": "60",
            "mode_amortissement": "LINEAIRE", "compte_amortissement": self.compte_amort.pk,
            "compte_dotation": self.compte_dotation.pk, "journal_amortissement": self.journal.pk,
            "vehicule": "", "reference_serie": "UI-001", "emplacement": "Parc",
            "motif": "Renouvellement UI",
        })
        self.assertEqual(response.status_code, 302, response.content.decode("utf-8")[-6000:])
        nouvelle = Immobilisation.objects.get(designation="Autocar UI")
        echange = EchangeImmobilisation.objects.get(immobilisation_nouvelle=nouvelle)
        self.assertEqual(echange.soulte_ttc, Decimal("30000"))
        self.assertEqual(nouvelle.ecriture_acquisition, echange.ecriture_acquisition)
        detail = self.client.get(reverse("garage:immobilisation_detail", args=[nouvelle.pk]))
        self.assertContains(detail, "acquis par échange")


    def _sortie_plus_value(self, gain=Decimal("40000")):
        from .models_magasin import SortieImmobilisation, comptabiliser_dotation, comptabiliser_sortie

        ancienne = self.fiche(
            designation="Ancien autocar générant une plus-value",
            date_acquisition=datetime.date(2026, 1, 1),
            date_mise_en_service=datetime.date(2026, 1, 1),
            valeur_origine=Decimal("120000"),
            duree_mois=60,
        )
        comptabiliser_dotation(
            ancienne, datetime.date(2026, 1, 1), datetime.date(2026, 6, 29),
        )
        sortie = comptabiliser_sortie(
            ancienne, SortieImmobilisation.CESSION, datetime.date(2026, 6, 30),
            self.journal, self.compte_81, mode_comptable=SortieImmobilisation.HAO,
            prix_cession=ancienne.valeur_nette_comptable + gain,
            compte_produit_cession=self.compte_82, compte_contrepartie=self.compte_485,
            tiers=self.acquereur, journal_vente=self.journal_vente,
            reference_document="FACT-PV-REINVESTISSEMENT",
        )
        self.assertEqual(sortie.resultat_cession, gain)
        return sortie

    def _preparer_exercices_remploi(self):
        from apps.core.models import Exercice

        # Le dossier de recette peut déjà contenir ces codes avec des bornes
        # historiques différentes. Fixer explicitement les périodes garantit que
        # les acquisitions et les reprises testées trouvent leur exercice.
        for annee in (2027, 2028):
            Exercice.objects.update_or_create(
                code=str(annee),
                defaults={
                    "date_debut": datetime.date(annee, 1, 1),
                    "date_fin": datetime.date(annee, 12, 31),
                    "cloture": False,
                },
            )

    def _constituer_plus_value(self, sortie, montant=Decimal("40000")):
        from .models_magasin import constituer_engagement_plus_value

        self._preparer_exercices_remploi()
        return constituer_engagement_plus_value(
            sortie, datetime.date(2026, 12, 31), datetime.date(2027, 12, 31),
            montant, self.compte_851, self.compte_152, self.compte_861, self.journal,
            "Régime de réemploi confirmé par le conseil fiscal — dossier de recette",
            eligibilite_fiscale_confirmee=True,
        )

    def _nouvelle_immobilisation_remploi(self, mode="LINEAIRE"):
        self._preparer_exercices_remploi()
        from apps.comptabilite.models import Compte
        from apps.comptabilite.services import creer_ecriture
        from .models_magasin import Immobilisation

        compte_481, _ = Compte.objects.get_or_create(
            numero="481000", defaults={"intitule": "Fournisseurs d'investissements"},
        )
        if not compte_481.actif:
            compte_481.actif = True
            compte_481.save(update_fields=["actif"])
        journal_achat = Journal.objects.filter(type_journal=Journal.TYPE_ACHAT).first()
        if journal_achat is None:
            journal_achat = Journal.objects.create(
                code="AC-PV", intitule="Achats immobilisations réemploi", type_journal=Journal.TYPE_ACHAT,
            )
        duree = 24 if mode == "SOFTY" else 12
        nouvelle = self.fiche(
            designation=f"Autocar de remploi {mode}",
            date_acquisition=datetime.date(2027, 1, 1),
            date_mise_en_service=datetime.date(2027, 1, 1),
            valeur_origine=Decimal("150000"),
            valeur_residuelle=Decimal("0"),
            duree_mois=duree,
            mode_amortissement=mode,
            unite_oeuvre_libelle="km" if mode == "UNITE_OEUVRE" else "",
            unites_oeuvre_prevues=Decimal("1000") if mode == "UNITE_OEUVRE" else None,
        )
        ecriture = creer_ecriture(
            journal_achat, datetime.date(2027, 1, 1),
            f"Acquisition du bien de remploi {nouvelle.designation}",
            [
                {"compte": self.compte_immo, "debit": Decimal("150000")},
                {"compte": compte_481, "credit": Decimal("150000"), "tiers": self.fournisseur},
            ],
            reference=f"FACT-PV-{mode}", origine=f"FACT-PV-{mode}",
        )
        nouvelle.ecriture_acquisition = ecriture
        nouvelle.save(update_fields=["ecriture_acquisition"])
        return nouvelle

    def test_plus_value_reinvestissement_reprise_automatique_pour_les_trois_modes(self):
        from .models_magasin import (
            ReprisePlusValueAmortissement, affecter_remploi_plus_value, comptabiliser_dotation,
        )

        for mode in ("LINEAIRE", "SOFTY", "UNITE_OEUVRE"):
            sortie = self._sortie_plus_value()
            engagement = self._constituer_plus_value(sortie)
            nouvelle = self._nouvelle_immobilisation_remploi(mode)
            affectation = affecter_remploi_plus_value(
                engagement, nouvelle, Decimal("40000"), f"FACTURE-REMPLOI-{mode}",
            )
            if mode == "SOFTY":
                periodes = [
                    (datetime.date(2027, 1, 1), datetime.date(2027, 12, 31), None),
                    (datetime.date(2028, 1, 1), datetime.date(2028, 12, 31), None),
                ]
            elif mode == "UNITE_OEUVRE":
                periodes = [
                    (datetime.date(2027, 1, 1), datetime.date(2027, 6, 30), Decimal("500")),
                    (datetime.date(2027, 7, 1), datetime.date(2027, 12, 31), Decimal("500")),
                ]
            else:
                periodes = [
                    (datetime.date(2027, 1, 1), datetime.date(2027, 6, 30), None),
                    (datetime.date(2027, 7, 1), datetime.date(2027, 12, 31), None),
                ]
            for debut, fin, unites in periodes:
                comptabiliser_dotation(
                    nouvelle, debut, fin, unites_oeuvre_consommees=unites,
                )
            reprises = ReprisePlusValueAmortissement.objects.filter(affectation=affectation)
            self.assertEqual(reprises.count(), 2, mode)
            self.assertEqual(
                sum(reprises.values_list("montant", flat=True), Decimal("0")),
                Decimal("40000"),
                mode,
            )
            for reprise in reprises:
                self.assertEqual(reprise.ecriture.total_debit, reprise.ecriture.total_credit)
                self.assertEqual(
                    LigneEcriture.objects.get(ecriture=reprise.ecriture, compte=self.compte_152).debit,
                    reprise.montant,
                )
                self.assertEqual(
                    LigneEcriture.objects.get(ecriture=reprise.ecriture, compte=self.compte_861).credit,
                    reprise.montant,
                )
            self.assertEqual(affectation.solde, Decimal("0"), mode)
            self.assertEqual(engagement.solde, Decimal("0"), mode)

    def test_plus_value_non_remployee_est_reprise_apres_le_delai(self):
        from .models_magasin import ReprisePlusValueNonRemploi, comptabiliser_reprise_non_remploi

        sortie = self._sortie_plus_value()
        engagement = self._constituer_plus_value(sortie)
        reprise = comptabiliser_reprise_non_remploi(
            engagement, datetime.date(2027, 12, 31), "DECISION-REPRISE-PV-001",
        )
        self.assertEqual(reprise.montant, Decimal("40000"))
        self.assertEqual(engagement.solde, Decimal("0"))
        self.assertEqual(reprise.ecriture.total_debit, reprise.ecriture.total_credit)
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=reprise.ecriture, compte=self.compte_152).debit,
            Decimal("40000"),
        )
        self.assertEqual(
            LigneEcriture.objects.get(ecriture=reprise.ecriture, compte=self.compte_861).credit,
            Decimal("40000"),
        )
        self.assertEqual(ReprisePlusValueNonRemploi.objects.filter(engagement=engagement).count(), 1)
        with self.assertRaises(ValidationError) as contexte:
            comptabiliser_reprise_non_remploi(
                engagement, datetime.date(2027, 12, 31), "DECISION-REPRISE-PV-002",
            )
        self.assertTrue(
            any("déjà été reprise" in message for message in contexte.exception.messages),
            contexte.exception.messages,
        )

    def test_plus_value_reinvestissement_refuse_sans_validation_fiscale(self):
        from .models_magasin import EngagementPlusValueReinvestissement, constituer_engagement_plus_value

        sortie = self._sortie_plus_value()
        with self.assertRaisesMessage(ValidationError, "Confirmez l'éligibilité"):
            constituer_engagement_plus_value(
                sortie, datetime.date(2026, 12, 31), datetime.date(2027, 12, 31),
                Decimal("40000"), self.compte_851, self.compte_152, self.compte_861,
                self.journal, "Référence fiscale non confirmée",
                eligibilite_fiscale_confirmee=False,
            )
        self.assertEqual(EngagementPlusValueReinvestissement.objects.count(), 0)

    def test_ecran_plus_value_permet_constitution_et_affectation_a_un_nouvel_actif(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import AffectationPlusValueReinvestissement, EngagementPlusValueReinvestissement

        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-plus-value", "plus-value@example.com", "x",
        ))
        sortie = self._sortie_plus_value()
        detail_url = reverse("garage:immobilisation_detail", args=[sortie.immobilisation_id])
        self.assertContains(self.client.get(detail_url), "Plus-value de cession à réinvestir")
        response = self.client.post(
            reverse("garage:immobilisation_plus_value_constituer", args=[sortie.immobilisation_id]),
            {
                "date_constitution": "2026-12-31",
                "date_limite_remploi": "2027-12-31",
                "montant_engage": "40000",
                "compte_851": self.compte_851.pk,
                "compte_152": self.compte_152.pk,
                "compte_861": self.compte_861.pk,
                "journal": self.journal.pk,
                "reference_fiscale": "Validation fiscale de recette",
                "eligibilite_fiscale_confirmee": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        engagement = EngagementPlusValueReinvestissement.objects.get(sortie=sortie)
        nouvelle = self._nouvelle_immobilisation_remploi("LINEAIRE")
        self.assertContains(self.client.get(detail_url), "Affecter à un nouvel actif acquis dans le délai")
        response = self.client.post(
            reverse("garage:immobilisation_plus_value_affecter", args=[sortie.immobilisation_id]),
            {
                "immobilisation_nouvelle": nouvelle.pk,
                "montant_remploye": "40000",
                "reference_remploi": "FACTURE-REMPLOI-UI",
            },
        )
        self.assertEqual(response.status_code, 302)
        affectation = AffectationPlusValueReinvestissement.objects.get(
            engagement=engagement, immobilisation_nouvelle=nouvelle,
        )
        self.assertEqual(affectation.montant_remploye, Decimal("40000"))
        self.assertContains(
            self.client.get(reverse("garage:immobilisation_detail", args=[nouvelle.pk])),
            "incorpore un réemploi de plus-value",
        )


    def test_un_actif_deja_affecte_n_est_plus_propose_ni_reutilisable(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from .models_magasin import affecter_remploi_plus_value, AffectationPlusValueReinvestissement

        self.client.force_login(get_user_model().objects.create_superuser(
            "admin-remploi-unique", "remploi-unique@example.com", "x",
        ))
        premiere_sortie = self._sortie_plus_value()
        premier_engagement = self._constituer_plus_value(premiere_sortie)
        nouvelle = self._nouvelle_immobilisation_remploi("LINEAIRE")
        premiere_affectation = affecter_remploi_plus_value(
            premier_engagement, nouvelle, Decimal("20000"), "FACTURE-REMPLOI-UNIQUE-1",
        )

        seconde_sortie = self._sortie_plus_value()
        second_engagement = self._constituer_plus_value(seconde_sortie)
        detail_url = reverse("garage:immobilisation_detail", args=[seconde_sortie.immobilisation_id])
        page = self.client.get(detail_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(
            f'<option value="{nouvelle.pk}">',
            page.content.decode("utf-8"),
        )

        with self.assertRaisesMessage(ValidationError, "déjà affecté"):
            affecter_remploi_plus_value(
                second_engagement, nouvelle, Decimal("10000"), "FACTURE-REMPLOI-UNIQUE-2",
            )
        self.assertEqual(
            AffectationPlusValueReinvestissement.objects.filter(
                immobilisation_nouvelle=nouvelle,
            ).count(),
            1,
        )
        self.assertEqual(premiere_affectation.montant_remploye, Decimal("20000"))


    def test_inventaire_physique_snapshot_exclut_biens_futurs_et_sortis(self):
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_magasin import SortieImmobilisation
        from apps.garage.models_inventaire import ouvrir_inventaire_physique
        from apps.comptabilite.services import creer_ecriture

        jour = timezone.localdate()
        ancien = jour - datetime.timedelta(days=365)
        actif = self.fiche(
            designation="Groupe électrogène inventorié",
            reference_serie="SERIE-GEN-01",
            emplacement="Dépôt Bertoua",
            date_acquisition=ancien,
            date_mise_en_service=ancien,
        )
        futur = self.fiche(
            designation="Matériel futur",
            date_acquisition=jour + datetime.timedelta(days=1),
            date_mise_en_service=jour + datetime.timedelta(days=1),
        )
        sorti = self.fiche(
            designation="Matériel déjà sorti",
            date_acquisition=ancien,
            date_mise_en_service=ancien,
        )
        ecriture_sortie = creer_ecriture(
            self.journal, jour - datetime.timedelta(days=1), "Sortie fictive déjà comptabilisée",
            [{"compte": self.compte_485, "debit": 1000},
             {"compte": self.compte_81, "credit": 1000}],
        )
        SortieImmobilisation.objects.create(
            immobilisation=sorti,
            type_sortie=SortieImmobilisation.REBUT,
            mode_comptable=SortieImmobilisation.HAO,
            date_sortie=jour - datetime.timedelta(days=1),
            amortissements_cumules=0,
            valeur_nette_comptable=1000,
            compte_valeur_sortie=self.compte_81,
            journal_sortie=self.journal,
            ecriture_sortie=ecriture_sortie,
        )

        inventaire = ouvrir_inventaire_physique(
            jour, "Inventaire annuel fictif", utilisateur=None,
        )
        lignes = list(inventaire.lignes.select_related("immobilisation"))
        self.assertEqual([ligne.immobilisation_id for ligne in lignes], [actif.pk])
        self.assertNotIn(futur.pk, [ligne.immobilisation_id for ligne in lignes])
        self.assertNotIn(sorti.pk, [ligne.immobilisation_id for ligne in lignes])
        ligne = lignes[0]
        self.assertEqual(ligne.numero, actif.numero)
        self.assertEqual(ligne.reference_serie, "SERIE-GEN-01")
        self.assertEqual(ligne.emplacement, "Dépôt Bertoua")
        self.assertEqual(ligne.valeur_origine, Decimal("120000"))
        self.assertEqual(ligne.valeur_nette_comptable, Decimal("120000"))

    def test_inventaire_physique_refuse_cloture_sans_observation(self):
        from django.utils import timezone
        from django.core.exceptions import ValidationError
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, cloturer_inventaire_physique,
            InventairePhysiqueImmobilisation,
        )

        jour = timezone.localdate()
        self.fiche(
            designation="Pompe fictive",
            date_acquisition=jour - datetime.timedelta(days=30),
            date_mise_en_service=jour - datetime.timedelta(days=30),
        )
        inventaire = ouvrir_inventaire_physique(jour, "Inventaire incomplet")
        with self.assertRaisesMessage(ValidationError, "Observation manquante"):
            cloturer_inventaire_physique(inventaire)
        inventaire.refresh_from_db()
        self.assertEqual(inventaire.statut, InventairePhysiqueImmobilisation.BROUILLON)

    def test_inventaire_physique_absence_est_tracee_sans_ecriture_comptable(self):
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_observation_inventaire,
            cloturer_inventaire_physique, LigneInventairePhysiqueImmobilisation,
            InventairePhysiqueImmobilisation,
        )

        jour = timezone.localdate()
        fiche = self.fiche(
            designation="Ordinateur absent fictif",
            emplacement="Bureau siège",
            date_acquisition=jour - datetime.timedelta(days=365),
            date_mise_en_service=jour - datetime.timedelta(days=365),
        )
        inventaire = ouvrir_inventaire_physique(jour, "Inventaire des bureaux")
        ligne = inventaire.lignes.get(immobilisation=fiche)
        nombre_ecritures = Ecriture.objects.count()

        enregistrer_observation_inventaire(
            ligne, present=False, commentaire="Non retrouvé lors du passage au bureau.",
        )
        resultat = cloturer_inventaire_physique(inventaire)
        ligne.refresh_from_db()
        fiche.refresh_from_db()

        self.assertEqual(resultat.statut, InventairePhysiqueImmobilisation.VALIDE)
        self.assertEqual(ligne.ecarts, ["ABSENT"])
        self.assertEqual(inventaire.lignes.filter(present=False).count(), 1)
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)
        self.assertEqual(fiche.emplacement, "Bureau siège")
        with self.assertRaisesMessage(ValidationError, "déjà clôturé"):
            enregistrer_observation_inventaire(
                ligne, present=True, etat=LigneInventairePhysiqueImmobilisation.CONFORME,
                reference_serie_constatee="", emplacement_constate="Bureau siège",
            )

    def test_observation_verrouille_campagne_avant_ligne(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_observation_inventaire,
            LigneInventairePhysiqueImmobilisation,
        )

        jour = timezone.localdate()
        fiche = self.fiche(
            designation="Compresseur verrouillage",
            date_acquisition=jour - datetime.timedelta(days=30),
            date_mise_en_service=jour - datetime.timedelta(days=30),
        )
        inventaire = ouvrir_inventaire_physique(jour, "Ordre de verrouillage")
        ligne = inventaire.lignes.get(immobilisation=fiche)

        with CaptureQueriesContext(connection) as capture:
            enregistrer_observation_inventaire(
                ligne, present=True,
                etat=LigneInventairePhysiqueImmobilisation.CONFORME,
            )

        requetes = [q["sql"].lower() for q in capture.captured_queries]
        verrou_campagne = next(
            i for i, sql in enumerate(requetes)
            if "garage_inventairephysiqueimmobilisation" in sql
        )
        verrou_ligne = next(
            i for i, sql in enumerate(requetes)
            if "garage_ligneinventairephysiqueimmobilisation" in sql
        )
        self.assertLess(
            verrou_campagne, verrou_ligne,
            "L'observation doit verrouiller la campagne avant sa ligne, comme la clôture.",
        )

    def test_inventaire_physique_signale_serie_emplacement_et_etat_sans_corriger_fiche(self):
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_observation_inventaire,
            cloturer_inventaire_physique, LigneInventairePhysiqueImmobilisation,
        )

        jour = timezone.localdate()
        fiche = self.fiche(
            designation="Compresseur fictif",
            reference_serie="COMP-001",
            emplacement="Atelier principal",
            date_acquisition=jour - datetime.timedelta(days=400),
            date_mise_en_service=jour - datetime.timedelta(days=400),
        )
        inventaire = ouvrir_inventaire_physique(jour, "Inventaire atelier")
        ligne = inventaire.lignes.get(immobilisation=fiche)
        nombre_ecritures = Ecriture.objects.count()

        enregistrer_observation_inventaire(
            ligne, present=True,
            etat=LigneInventairePhysiqueImmobilisation.A_REPARER,
            reference_serie_constatee="COMP-009",
            emplacement_constate="Atelier annexe",
            commentaire="Plaque de série différente ; contrôle technique demandé.",
        )
        cloturer_inventaire_physique(inventaire)
        ligne.refresh_from_db()
        fiche.refresh_from_db()

        self.assertCountEqual(ligne.ecarts, ["SERIE", "EMPLACEMENT", "ETAT"])
        self.assertEqual(fiche.reference_serie, "COMP-001")
        self.assertEqual(fiche.emplacement, "Atelier principal")
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)

    def test_ecran_inventaire_physique_cree_observe_et_cloture(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_inventaire import InventairePhysiqueImmobilisation

        jour = timezone.localdate()
        vehicule = Vehicule.objects.create(immatriculation="INV-PHYS-01", nombre_places=30)
        fiche = self.fiche(
            designation="Véhicule de service fictif",
            date_acquisition=jour - datetime.timedelta(days=200),
            date_mise_en_service=jour - datetime.timedelta(days=200),
            vehicule=vehicule,
        )
        utilisateur = get_user_model().objects.create_superuser(
            "inventaire-physique", "inventaire-physique@example.com", "x",
        )
        self.client.force_login(utilisateur)
        self.assertEqual(self.client.get(reverse("garage:inventaires_physiques")).status_code, 200)
        reponse = self.client.post(
            reverse("garage:inventaire_physique_creer"),
            {"date_inventaire": jour.isoformat(), "intitule": "Inventaire recette écran"},
        )
        self.assertEqual(reponse.status_code, 302)
        inventaire = InventairePhysiqueImmobilisation.objects.get(intitule="Inventaire recette écran")
        ligne = inventaire.lignes.get(immobilisation=fiche)
        nombre_ecritures = Ecriture.objects.count()
        url = reverse("garage:inventaire_physique_detail", args=[inventaire.pk])
        reponse = self.client.post(url, {
            "action": "observer", "ligne": ligne.pk, "present": "oui",
            "etat": "CONFORME", "reference_serie_constatee": "",
            "emplacement_constate": "", "vehicule_immatriculation_constatee": "INV-PHYS-01",
            "commentaire": "",
        })
        self.assertEqual(reponse.status_code, 302)
        ligne.refresh_from_db()
        self.assertEqual(ligne.vehicule_immatriculation_constatee, "INV-PHYS-01")
        self.assertEqual(ligne.ecarts, [])
        reponse = self.client.post(url, {"action": "cloturer"})
        self.assertEqual(reponse.status_code, 302)
        inventaire.refresh_from_db()
        self.assertEqual(inventaire.statut, InventairePhysiqueImmobilisation.VALIDE)
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)
        self.assertEqual(self.client.get(url).status_code, 200)


    def test_snapshot_inventaire_arrete_amortissements_et_depreciations_a_la_date(self):
        from django.utils import timezone
        from apps.garage.models_inventaire import ouvrir_inventaire_physique
        from apps.garage.models_magasin import (
            comptabiliser_dotation, comptabiliser_ajustement_depreciation,
        )

        jour = timezone.localdate()
        veille = jour - datetime.timedelta(days=1)
        fiche = self.fiche(
            designation="Matériel avec mouvements postérieurs",
            date_acquisition=veille,
            date_mise_en_service=jour,
        )
        comptabiliser_dotation(fiche, jour, jour)
        comptabiliser_ajustement_depreciation(
            fiche, jour, Decimal("100000"),
            self.compte_2945, self.compte_6914, self.journal,
            mode_comptable="EXPLOITATION",
            motif="Évaluation postérieure à la date de l'inventaire",
        )

        inventaire = ouvrir_inventaire_physique(veille, "Inventaire avant mouvements")
        ligne = inventaire.lignes.get(immobilisation=fiche)
        self.assertEqual(ligne.amortissements_cumules, Decimal("0"))
        self.assertEqual(ligne.depreciations_cumulees, Decimal("0"))
        self.assertEqual(ligne.valeur_nette_comptable, Decimal("120000"))


    def test_export_excel_inventaire_restitue_snapshot_et_constats_sans_formule(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_observation_inventaire,
            cloturer_inventaire_physique, LigneInventairePhysiqueImmobilisation,
        )
        from apps.reporting.exports import TYPE_XLSX

        jour = timezone.localdate()
        vehicule = Vehicule.objects.create(immatriculation="INV-XLSX-01", nombre_places=30)
        designation = '=HYPERLINK("https://example.invalid")'
        fiche = self.fiche(
            designation=designation,
            reference_serie="SER-001",
            emplacement="Dépôt Bertoua",
            vehicule=vehicule,
            date_acquisition=jour - datetime.timedelta(days=30),
            date_mise_en_service=jour - datetime.timedelta(days=30),
        )
        inventaire = ouvrir_inventaire_physique(jour, "Export Excel fictif")
        ligne = inventaire.lignes.get(immobilisation=fiche)
        enregistrer_observation_inventaire(
            ligne, present=True,
            etat=LigneInventairePhysiqueImmobilisation.CONFORME,
            reference_serie_constatee="SER-001",
            emplacement_constate="Dépôt Bertoua",
            vehicule_immatriculation_constatee="INV-XLSX-01",
        )
        cloturer_inventaire_physique(inventaire)
        nombre_ecritures = Ecriture.objects.count()

        utilisateur = get_user_model().objects.create_superuser(
            "export-inventaire", "export-inventaire@example.com", "x",
        )
        self.client.force_login(utilisateur)
        url = reverse("garage:inventaire_physique_export", args=[inventaire.pk])
        reponse = self.client.get(url)
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse["Content-Type"], TYPE_XLSX)
        self.assertIn(".xlsx", reponse["Content-Disposition"])

        classeur = load_workbook(BytesIO(reponse.content), data_only=False)
        self.addCleanup(classeur.close)
        self.assertEqual(classeur.sheetnames, ["Données", "Critères"])
        page = classeur["Données"]
        entetes = [cell.value for cell in page[1]]
        ligne_excel = [cell.value for cell in page[2]]
        colonnes = {nom: index for index, nom in enumerate(entetes)}
        self.assertEqual(ligne_excel[colonnes["UID immobilisation"]], str(fiche.uid))
        self.assertEqual(ligne_excel[colonnes["Désignation"]], designation)
        self.assertEqual(page.cell(2, colonnes["Désignation"] + 1).data_type, "s")
        self.assertEqual(ligne_excel[colonnes["Présence"]], "Présent")
        self.assertEqual(ligne_excel[colonnes["Véhicule attendu"]], "INV-XLSX-01")
        self.assertEqual(ligne_excel[colonnes["Véhicule constaté"]], "INV-XLSX-01")
        self.assertIn(ligne_excel[colonnes["Écarts"]], ("", None))
        self.assertEqual(
            Decimal(str(ligne_excel[colonnes["Valeur brute (FCFA)"]])),
            Decimal("120000"),
        )
        self.assertEqual(page.freeze_panes, "A2")
        self.assertTrue(page.auto_filter.ref)
        self.assertFalse(any(
            cellule.data_type == "f"
            for feuille in classeur for rang in feuille.iter_rows()
            for cellule in rang
        ))
        criteres = dict(list(classeur["Critères"].values)[1:])
        self.assertEqual(criteres["Référence"], inventaire.reference)
        self.assertEqual(criteres["Statut"], "Clôturé")
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)

        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)


    """Les campagnes et observations ne peuvent jamais être écrites dans une copie."""

    def test_observation_refuse_copie_miroir(self):
        from apps.garage.models_inventaire import enregistrer_observation_inventaire

        ligne = SimpleNamespace(pk=1, _state=SimpleNamespace(db="miroir"))
        with self.assertRaisesMessage(ValidationError, "lecture"):
            enregistrer_observation_inventaire(ligne, present=True, etat="CONFORME")

    def test_cloture_refuse_copie_miroir(self):
        from apps.garage.models_inventaire import cloturer_inventaire_physique

        inventaire = SimpleNamespace(pk=1, _state=SimpleNamespace(db="miroir"))
        with self.assertRaisesMessage(ValidationError, "lecture"):
            cloturer_inventaire_physique(inventaire)

    def test_ouverture_refuse_la_saisie_pendant_la_synchronisation_sage(self):
        from apps.garage.models_inventaire import ouvrir_inventaire_physique

        with patch(
            "apps.core.synchronisation.verifier_saisie",
            side_effect=ValidationError("saisie interdite"),
        ) as verifier:
            with self.assertRaisesMessage(ValidationError, "saisie interdite"):
                ouvrir_inventaire_physique(datetime.date.today(), "Inventaire fictif")
        verifier.assert_called_once_with("la saisie du garage")


    def test_inventaire_physique_accepte_un_bien_decouvert_sans_fiche_sans_ecriture(self):
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_inventaire import (
            BienDecouvertInventairePhysique, ouvrir_inventaire_physique,
            enregistrer_bien_decouvert_inventaire, cloturer_inventaire_physique,
        )
        from apps.garage.models_magasin import Immobilisation

        jour = timezone.localdate()
        nombre_actifs = Immobilisation.objects.count()
        nombre_ecritures = Ecriture.objects.count()
        inventaire = ouvrir_inventaire_physique(jour, "Découverte hors registre")
        self.assertEqual(inventaire.lignes.count(), 0)

        bien = enregistrer_bien_decouvert_inventaire(
            inventaire,
            designation="Groupe électrogène trouvé sans fiche",
            quantite="2.50",
            unite="unités",
            reference_serie="GEN-DEC-001",
            emplacement="Dépôt secondaire",
            vehicule_immatriculation="",
            etat="A_VERIFIER",
            commentaire="Plaque patrimoniale absente ; origine à rechercher.",
        )
        self.assertIsInstance(bien, BienDecouvertInventairePhysique)
        self.assertEqual(bien.quantite, Decimal("2.50"))
        self.assertTrue(bien.reference)
        self.assertEqual(Immobilisation.objects.count(), nombre_actifs)
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)

        cloturer_inventaire_physique(inventaire)
        inventaire.refresh_from_db()
        self.assertEqual(inventaire.statut, "VALIDE")
        with self.assertRaisesMessage(ValidationError, "déjà clôturé"):
            enregistrer_bien_decouvert_inventaire(
                inventaire, designation="Ajout tardif", etat="CONFORME",
            )
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)

    def test_inventaire_physique_refuse_quantite_decouverte_invalide(self):
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
        )

        inventaire = ouvrir_inventaire_physique(
            timezone.localdate(), "Quantité découverte invalide",
        )
        for valeur in ("0", "-1", "NaN", "invalide"):
            with self.subTest(quantite=valeur):
                with self.assertRaises(ValidationError):
                    enregistrer_bien_decouvert_inventaire(
                        inventaire, designation="Objet fictif", quantite=valeur,
                        etat="CONFORME",
                    )
        self.assertEqual(inventaire.biens_decouverts.count(), 0)

    def test_ecran_inventaire_physique_enregistre_un_bien_sans_fiche(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_inventaire import ouvrir_inventaire_physique

        utilisateur = get_user_model().objects.create_superuser(
            "inventaire-decouvert", "inventaire-decouvert@example.com", "x",
        )
        self.client.force_login(utilisateur)
        inventaire = ouvrir_inventaire_physique(
            timezone.localdate(), "Recensement des biens découverts",
        )
        nombre_ecritures = Ecriture.objects.count()
        url = reverse("garage:inventaire_physique_detail", args=[inventaire.pk])
        reponse = self.client.post(url, {
            "action": "decouvert",
            "designation": "Compresseur sans numéro patrimonial",
            "quantite": "1",
            "unite": "pièce",
            "reference_serie": "COMP-DEC-01",
            "emplacement": "Atelier",
            "vehicule_immatriculation": "",
            "etat": "CONFORME",
            "commentaire": "",
        })
        self.assertEqual(reponse.status_code, 302)
        page = self.client.get(url)
        self.assertContains(page, "Compresseur sans numéro patrimonial")
        self.assertContains(page, "Biens découverts sans fiche")
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)

    def test_export_excel_inclut_les_biens_decouverts_sans_fiche_comme_texte(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
        )
        from apps.reporting.exports import TYPE_XLSX

        inventaire = ouvrir_inventaire_physique(
            timezone.localdate(), "Export des découvertes sans fiche",
        )
        designation = '=HYPERLINK("https://example.invalid")'
        enregistrer_bien_decouvert_inventaire(
            inventaire,
            designation=designation,
            quantite="3",
            unite="cartons",
            reference_serie="",
            emplacement="Magasin",
            etat="CONFORME",
        )
        utilisateur = get_user_model().objects.create_superuser(
            "export-decouvert", "export-decouvert@example.com", "x",
        )
        self.client.force_login(utilisateur)
        reponse = self.client.get(
            reverse("garage:inventaire_physique_export", args=[inventaire.pk]),
        )
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse["Content-Type"], TYPE_XLSX)

        classeur = load_workbook(BytesIO(reponse.content), data_only=False)
        self.addCleanup(classeur.close)
        page = classeur["Données"]
        entetes = [cell.value for cell in page[1]]
        colonnes = {nom: index for index, nom in enumerate(entetes)}
        ligne = [cell.value for cell in page[2]]
        self.assertEqual(ligne[colonnes["Type de ligne"]], "Bien découvert sans fiche")
        self.assertEqual(ligne[colonnes["Désignation"]], designation)
        self.assertEqual(page.cell(2, colonnes["Désignation"] + 1).data_type, "s")
        self.assertEqual(ligne[colonnes["Quantité"]], 3)
        self.assertEqual(ligne[colonnes["Unité"]], "cartons")
        self.assertEqual(ligne[colonnes["Écarts"]], "SANS_FICHE")
        self.assertFalse(any(
            cellule.data_type == "f"
            for feuille in classeur for rang in feuille.iter_rows()
            for cellule in rang
        ))

    def test_inventaire_physique_vide_ne_peut_pas_etre_cloture(self):
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, cloturer_inventaire_physique,
        )

        inventaire = ouvrir_inventaire_physique(
            timezone.localdate(), "Campagne sans bien",
        )
        with self.assertRaisesMessage(ValidationError, "Un inventaire vide"):
            cloturer_inventaire_physique(inventaire)


    def test_bien_decouvert_corrige_avant_cloture_conserve_uid_reference_et_auteur_initial(self):
        from django.contrib.auth import get_user_model
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_magasin import Immobilisation
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
            modifier_bien_decouvert_inventaire,
        )

        utilisateur = get_user_model().objects.create_user(
            "correction-inventaire", "correction-inventaire@example.com", "x",
        )
        inventaire = ouvrir_inventaire_physique(timezone.localdate(), "Correction des découvertes")
        bien = enregistrer_bien_decouvert_inventaire(
            inventaire, designation="Compresseur saisi par erreur", quantite="1",
            unite="pièce", etat="CONFORME",
        )
        uid, reference, observe_le = bien.uid, bien.reference, bien.observe_le
        nombre_actifs, nombre_ecritures = Immobilisation.objects.count(), Ecriture.objects.count()

        corrige = modifier_bien_decouvert_inventaire(
            bien, designation="Compresseur confirmé", quantite="2,50",
            unite="unités", reference_serie="COMP-250", emplacement="Atelier central",
            etat="A_REPARER", commentaire="Courroie à remplacer.", utilisateur=utilisateur,
        )
        corrige.refresh_from_db()
        self.assertEqual(corrige.uid, uid)
        self.assertEqual(corrige.reference, reference)
        self.assertEqual(corrige.observe_le, observe_le)
        self.assertEqual(corrige.designation, "Compresseur confirmé")
        self.assertEqual(corrige.quantite, Decimal("2.50"))
        self.assertEqual(corrige.reference_serie, "COMP-250")
        self.assertEqual(corrige.modifie_par, utilisateur)
        self.assertIsNotNone(corrige.modifie_le)
        self.assertEqual(Immobilisation.objects.count(), nombre_actifs)
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)

    def test_annulation_bien_decouvert_conserve_trace_et_ne_compte_plus(self):
        from django.contrib.auth import get_user_model
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
            annuler_bien_decouvert_inventaire, cloturer_inventaire_physique,
        )

        utilisateur = get_user_model().objects.create_user(
            "annulation-inventaire", "annulation-inventaire@example.com", "x",
        )
        inventaire = ouvrir_inventaire_physique(timezone.localdate(), "Annulation des découvertes")
        bien = enregistrer_bien_decouvert_inventaire(
            inventaire, designation="Objet saisi deux fois", etat="CONFORME",
        )
        annule = annuler_bien_decouvert_inventaire(
            bien, "Doublon de saisie confirmé sur le terrain.", utilisateur=utilisateur,
        )
        annule.refresh_from_db()
        inventaire.refresh_from_db()
        self.assertEqual(annule.pk, bien.pk)
        self.assertEqual(annule.annule_par, utilisateur)
        self.assertEqual(annule.motif_annulation, "Doublon de saisie confirmé sur le terrain.")
        self.assertIsNotNone(annule.annule_le)
        self.assertEqual(inventaire.nombre_biens_decouverts, 0)
        self.assertEqual(inventaire.nombre_anomalies, 0)
        self.assertEqual(inventaire.biens_decouverts.count(), 1)
        with self.assertRaisesMessage(ValidationError, "inventaire vide"):
            cloturer_inventaire_physique(inventaire)
        with self.assertRaisesMessage(ValidationError, "déjà annulé"):
            annuler_bien_decouvert_inventaire(bien, "Nouvelle tentative")

    def test_correction_et_annulation_bien_decouvert_refusees_apres_cloture(self):
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
            modifier_bien_decouvert_inventaire, annuler_bien_decouvert_inventaire,
            cloturer_inventaire_physique,
        )

        inventaire = ouvrir_inventaire_physique(timezone.localdate(), "Découverte clôturée")
        bien = enregistrer_bien_decouvert_inventaire(
            inventaire, designation="Groupe électrogène", etat="CONFORME",
        )
        cloturer_inventaire_physique(inventaire)
        with self.assertRaisesMessage(ValidationError, "déjà clôturé"):
            modifier_bien_decouvert_inventaire(
                bien, designation="Désignation modifiée", etat="CONFORME",
            )
        with self.assertRaisesMessage(ValidationError, "déjà clôturé"):
            annuler_bien_decouvert_inventaire(bien, "Erreur de saisie")

    def test_ecran_corrige_et_annule_une_decouverte_sans_effacer_l_historique(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
            BienDecouvertInventairePhysique,
        )

        utilisateur = get_user_model().objects.create_superuser(
            "admin-correction-inventaire", "admin-correction-inventaire@example.com", "x",
        )
        self.client.force_login(utilisateur)
        inventaire = ouvrir_inventaire_physique(timezone.localdate(), "Écran correction découverte")
        bien = enregistrer_bien_decouvert_inventaire(
            inventaire, designation="Armoire saisie", quantite="1",
            unite="pièce", etat="CONFORME",
        )
        url = reverse("garage:inventaire_physique_detail", args=[inventaire.pk])
        response = self.client.post(url, {
            "action": "modifier_decouvert", "bien": bien.pk,
            "designation": "Armoire métallique confirmée", "quantite": "3",
            "unite": "unités", "reference_serie": "ARM-003", "emplacement": "Atelier",
            "vehicule_immatriculation": "", "etat": "CONFORME", "commentaire": "",
        })
        self.assertEqual(response.status_code, 302)
        bien.refresh_from_db()
        self.assertEqual(bien.designation, "Armoire métallique confirmée")
        response = self.client.post(url, {
            "action": "annuler_decouvert", "bien": bien.pk,
            "motif_annulation": "Constat en doublon.",
        })
        self.assertEqual(response.status_code, 302)
        bien.refresh_from_db()
        self.assertIsNotNone(bien.annule_le)
        self.assertContains(self.client.get(url), "Constat en doublon.")
        self.assertEqual(BienDecouvertInventairePhysique.objects.filter(pk=bien.pk).count(), 1)


    def test_correction_decouverte_verrouille_campagne_avant_constat(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
            modifier_bien_decouvert_inventaire, annuler_bien_decouvert_inventaire,
        )

        inventaire = ouvrir_inventaire_physique(timezone.localdate(), "Ordre de verrouillage découverte")
        bien = enregistrer_bien_decouvert_inventaire(
            inventaire, designation="Pompe de test", etat="CONFORME",
        )
        for operation in (
            lambda: modifier_bien_decouvert_inventaire(
                bien, designation="Pompe corrigée", etat="CONFORME",
            ),
            lambda: annuler_bien_decouvert_inventaire(bien, "Doublon de test."),
        ):
            with CaptureQueriesContext(connection) as capture:
                operation()
            requetes = [requete["sql"].lower() for requete in capture.captured_queries]
            campagne = next(
                i for i, sql in enumerate(requetes)
                if "garage_inventairephysiqueimmobilisation" in sql
            )
            constat = next(
                i for i, sql in enumerate(requetes)
                if "garage_biendecouvertinventairephysique" in sql
            )
            self.assertLess(campagne, constat)

    def test_etiquettes_pdf_qr_et_code128_incluent_actifs_et_excluent_annules(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from django.utils import timezone
        from apps.comptabilite.models import Ecriture
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique, enregistrer_bien_decouvert_inventaire,
            annuler_bien_decouvert_inventaire,
        )

        jour = timezone.localdate()
        fiche = self.fiche(
            designation="Compresseur étiqueté",
            date_acquisition=jour - datetime.timedelta(days=30),
            date_mise_en_service=jour - datetime.timedelta(days=30),
        )
        inventaire = ouvrir_inventaire_physique(jour, "Étiquettes QR et code-barres")
        actif = enregistrer_bien_decouvert_inventaire(
            inventaire, designation="Groupe électrogène actif", etat="CONFORME",
        )
        annule = enregistrer_bien_decouvert_inventaire(
            inventaire, designation="Objet annulé", etat="CONFORME",
        )
        annuler_bien_decouvert_inventaire(annule, "Doublon confirmé.")
        utilisateur = get_user_model().objects.create_superuser(
            "admin-etiquettes", "admin-etiquettes@example.com", "x",
        )
        self.client.force_login(utilisateur)
        nombre_ecritures = Ecriture.objects.count()
        response = self.client.get(reverse(
            "garage:inventaire_physique_etiquettes", args=[inventaire.pk],
        ))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertIn(str(fiche.uid).encode("ascii"), response.content)
        self.assertIn(str(actif.uid).encode("ascii"), response.content)
        self.assertIn(actif.reference.encode("ascii"), response.content)
        self.assertNotIn(str(annule.uid).encode("ascii"), response.content)
        self.assertNotIn(annule.reference.encode("ascii"), response.content)
        self.assertEqual(Ecriture.objects.count(), nombre_ecritures)


    def test_compteurs_inventaire_reutilisent_le_prefetch_sans_requete_par_campagne(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.utils import timezone
        from apps.garage.models_inventaire import (
            ouvrir_inventaire_physique,
            enregistrer_bien_decouvert_inventaire,
            annuler_bien_decouvert_inventaire,
            InventairePhysiqueImmobilisation,
        )

        campagnes = [
            ouvrir_inventaire_physique(timezone.localdate(), f"Campagne compteur {index}")
            for index in range(3)
        ]
        actifs = []
        for index, campagne in enumerate(campagnes):
            actifs.append(enregistrer_bien_decouvert_inventaire(
                campagne, designation=f"Bien découvert {index}", etat="CONFORME",
            ))
        annuler_bien_decouvert_inventaire(actifs[1], "Doublon de recette.")

        with CaptureQueriesContext(connection) as capture:
            chargees = list(
                InventairePhysiqueImmobilisation.objects
                .prefetch_related("lignes", "biens_decouverts")
                .filter(pk__in=[campagne.pk for campagne in campagnes])
                .order_by("pk")
            )
            compteurs = [
                (campagne.nombre_lignes, campagne.nombre_comptees,
                 campagne.nombre_absentes, campagne.nombre_biens_decouverts,
                 campagne.nombre_anomalies)
                for campagne in chargees
            ]

        # Une requête pour les campagnes, une pour les lignes et une pour
        # les découvertes. Les propriétés ne doivent pas ajouter de COUNT
        # corrélé par inventaire.
        self.assertEqual(len(capture), 3, [q["sql"] for q in capture.captured_queries])
        self.assertEqual([c[3] for c in compteurs], [1, 0, 1])
        self.assertEqual([c[4] for c in compteurs], [1, 0, 1])


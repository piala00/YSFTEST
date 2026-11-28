import datetime
from decimal import Decimal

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

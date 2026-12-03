"""Synchronisation automatique par boîte aux lettres : lots chiffrés, dossier partagé ou relais Internet.

Les dossiers (direction, Douala, relais) sont des bases séparées, lancées dans des processus distincts, comme sur
des serveurs différents : ils ne partagent que la boîte aux lettres.
"""
import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from . import lots
from .scenario import RACINE, Dossier, lots_de
from .synchro import DossierPartage, chiffrer, dechiffrer

ECRITURE = """
import datetime, json
from apps.comptabilite.models import Compte, Journal
from apps.comptabilite.services import creer_ecriture
for n, i in (("6222000", "Locations de bâtiments"), ("5711000", "Caisse")):
    Compte.objects.get_or_create(numero=n, defaults={{"intitule": i}})
creer_ecriture(Journal.objects.get(code="OD"), datetime.date.today(), "{libelle}",
               [{{"compte": Compte.objects.get(numero="6222000"), "debit": 1000}},
                {{"compte": Compte.objects.get(numero="5711000"), "credit": 1000}}])
print(json.dumps(1))"""

RECUES = """
import json
from apps.comptabilite.models import Ecriture
print(json.dumps(sorted(Ecriture.objects.filter(site_origine="DLA").values_list("libelle", flat=True))))"""

DEMANDE = """
import json
from apps.comptabilite.models import Ecriture
from apps.echanges import corrections
d = corrections.demander(Ecriture.objects.filter(site_origine="DLA").first(), "Compte à revoir", "", "chef")
print(json.dumps(d.numero))"""

STATUT = """
import json
from apps.echanges.models import DemandeCorrection
print(json.dumps({d.numero: d.statut for d in DemandeCorrection.objects.all()}))"""


class ChiffrementTests(SimpleTestCase):
    def test_aller_retour_et_refus(self):
        lot = b'{"faits": [1, 2, 3]}' * 50
        c = chiffrer(lot, "cle-partagee", "DLA", "SIEGE")
        self.assertNotIn(b"faits", c)                                       # la boîte ne lit rien
        self.assertEqual(dechiffrer(c, "cle-partagee", "DLA", "SIEGE"), lot)
        self.assertNotEqual(c, chiffrer(lot, "cle-partagee", "DLA", "SIEGE"))   # nonce différent à chaque fois
        abime = c[:-1] + bytes([c[-1] ^ 1])
        for essai in (lambda: dechiffrer(c, "autre-cle", "DLA", "SIEGE"),     # mauvaise clé
                      lambda: dechiffrer(c, "cle-partagee", "YDE", "SIEGE"),  # autre expéditeur
                      lambda: dechiffrer(c, "cle-partagee", "SIEGE", "DLA"),  # renvoyé dans l'autre sens
                      lambda: dechiffrer(abime, "cle-partagee", "DLA", "SIEGE"),
                      lambda: dechiffrer(b"PK\x03\x04 pas un lot", "cle-partagee", "DLA", "SIEGE")):
            with self.assertRaises(lots.LotInvalide):
                essai()

    def test_dossier_partage(self):
        with tempfile.TemporaryDirectory() as racine:
            b = DossierPartage(racine)
            b.deposer("SIEGE", "a.erpx.chiffre", b"1")
            self.assertEqual(b.lister("SIEGE"), ["a.erpx.chiffre"])
            self.assertEqual(b.lister("DLA"), [])
            self.assertEqual(b.lire("SIEGE", "a.erpx.chiffre"), b"1")
            b.retirer("SIEGE", "a.erpx.chiffre")
            self.assertEqual(b.lister("SIEGE"), [])
            self.assertEqual(list(Path(racine, "SIEGE").iterdir()), [])     # pas de fichier provisoire oublié


def _installer(travail):
    siege, dla = Dossier(travail, "siege"), Dossier(travail, "douala")
    for d in (siege, dla):
        d.creer()
    siege.manage("echanges", "siege", "--code", "SIEGE", "--nom", "Direction")
    siege.manage("echanges", "agence", "--code", "DLA", "--nom", "Agence de Douala")
    dla.manage("echanges", "installer",
               lots_de(siege.manage("echanges", "installation", "--agence", "DLA", "--dossier", travail))[0])
    return siege, dla


class SynchronisationDossierPartageTests(SimpleTestCase):
    def test_montee_descente_et_rien_de_vide(self):
        with tempfile.TemporaryDirectory() as travail:
            siege, dla = _installer(travail)
            boite = str(Path(travail) / "boite")
            sync = ("echanges", "synchroniser", "--dossier-partage", boite)
            dla.py(ECRITURE.format(libelle="Loyer d'octobre"))
            self.assertIn("1 lot(s) envoyé(s)", dla.manage(*sync))
            self.assertEqual(len(list(Path(boite, "SIEGE").glob("*.erpx.chiffre"))), 1)
            self.assertIn("1 lot(s) reçu(s)", siege.manage(*sync))
            self.assertEqual(siege.py(RECUES), ["Loyer d'octobre"])
            self.assertEqual(list(Path(boite, "SIEGE").glob("*")), [])       # retiré après intégration

            # La direction signale l'erreur : la demande descend, l'accusé de réception remonte
            numero = siege.py(DEMANDE)
            siege.manage(*sync)
            dla.manage(*sync)
            self.assertEqual(dla.py(STATUT), {numero: "RECUE"})
            siege.manage(*sync)
            self.assertEqual(siege.py(STATUT), {numero: "RECUE"})

            # Rien de nouveau : aucun lot vide n'est déposé
            for d in (siege, dla):
                self.assertIn("0 lot(s) envoyé(s) · 0 lot(s) reçu(s)", d.manage(*sync))

            # Un fichier étranger dans la boîte est signalé et laissé en place, sans rien bloquer
            Path(boite, "SIEGE", "photo.erpx.chiffre").write_bytes(b"x")
            dla.py(ECRITURE.format(libelle="Loyer de novembre"))
            dla.manage(*sync)
            sortie = siege.manage(*sync)
            self.assertIn("fichier inattendu", sortie)
            self.assertEqual(siege.py(RECUES), ["Loyer d'octobre", "Loyer de novembre"])
            self.assertTrue(Path(boite, "SIEGE", "photo.erpx.chiffre").exists())


def _port_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SynchronisationRelaisInternetTests(SimpleTestCase):
    """Bout en bout : un vrai serveur relais (sa propre base), l'agence et la direction passent par HTTP."""

    def test_par_le_relais(self):
        with tempfile.TemporaryDirectory() as travail:
            siege, dla = _installer(travail)
            relais = Dossier(travail, "relais")
            relais.env.update(RELAIS_ACTIF="1", RELAIS_DOSSIER=str(Path(travail) / "stock-relais"), DEBUG="0",
                              ALLOWED_HOSTS="127.0.0.1")
            relais.manage("migrate", "-v0")
            jetons = {code: relais.manage("relais_site", "--code", code).strip().splitlines()[-1] for code in ("SIEGE", "DLA")}
            port = _port_libre()
            serveur = subprocess.Popen([sys.executable, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"],
                                       cwd=RACINE, env=relais.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(serveur.wait, 10)
            self.addCleanup(serveur.terminate)
            url = f"http://127.0.0.1:{port}"
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"{url}/relais/v1/boites/SIEGE/", timeout=1)
                except urllib.error.HTTPError:
                    break                                                  # 401 : le serveur répond
                except OSError:
                    time.sleep(0.2)

            def sync(dossier, code):
                return dossier.manage("echanges", "synchroniser", "--relais-url", url, "--relais-jeton", jetons[code])

            dla.py(ECRITURE.format(libelle="Loyer d'octobre"))
            self.assertIn("1 lot(s) envoyé(s)", sync(dla, "DLA"))
            self.assertIn("1 lot(s) reçu(s)", sync(siege, "SIEGE"))
            self.assertEqual(siege.py(RECUES), ["Loyer d'octobre"])
            self.assertEqual(relais.py("from apps.relais.models import LotDepose; import json; "
                                       "print(json.dumps(LotDepose.objects.count()))"), 0)
            # Le relais ne garde rien de lisible : seuls des lots chiffrés y transitent
            numero = siege.py(DEMANDE)
            sync(siege, "SIEGE")
            stock = list(Path(travail, "stock-relais", "DLA").glob("*"))
            self.assertEqual(len(stock), 1)
            self.assertNotIn(numero.encode(), stock[0].read_bytes())
            sync(dla, "DLA")
            self.assertEqual(dla.py(STATUT), {numero: "RECUE"})
            # Un mauvais jeton : la synchronisation le dit, sans rien casser
            sortie = dla.manage("echanges", "synchroniser", "--relais-url", url, "--relais-jeton", "faux")
            self.assertIn("401", sortie)


class CloturesJourneeMultiSitesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)

    def test_une_cloture_distante_ne_valide_pas_le_service_local(self):
        import datetime
        from apps.transport.models_caisse import ClotureJournee, anomalies_du_jour

        jour = datetime.date(2040, 1, 2)
        ClotureJournee.objects.create(date=jour, perimetre=ClotureJournee.BILLETTERIE,
                                      site_origine="DLA", cloture_par_nom="Chef Douala")
        _, signales = anomalies_du_jour(jour, ClotureJournee.AGENCE)
        self.assertIn("Service Billetterie pas clôturé", signales)

        ClotureJournee.objects.create(date=jour, perimetre=ClotureJournee.BILLETTERIE, site_origine="")
        _, signales = anomalies_du_jour(jour, ClotureJournee.AGENCE)
        self.assertNotIn("Service Billetterie pas clôturé", signales)

    def test_siege_et_agences_peuvent_cloturer_le_meme_jour(self):
        from django.utils import timezone
        from apps.transport.models_caisse import ClotureJournee, cloturer_journee

        jour = timezone.localdate()
        dla = ClotureJournee.objects.create(date=jour, perimetre=ClotureJournee.AGENCE,
                                            site_origine="DLA", cloture_par_nom="Chef Douala")
        yde = ClotureJournee.objects.create(date=jour, perimetre=ClotureJournee.AGENCE,
                                            site_origine="YDE", cloture_par_nom="Chef Yaoundé")
        siege = cloturer_journee(jour, ClotureJournee.AGENCE, None, "Clôture du siège")
        self.assertEqual(siege.site_origine, "")
        self.assertEqual(ClotureJournee.objects.filter(date=jour, perimetre=ClotureJournee.AGENCE).count(), 3)
        self.assertEqual({dla.site_origine, yde.site_origine, siege.site_origine}, {"", "DLA", "YDE"})

        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ClotureJournee.objects.create(date=jour, perimetre=ClotureJournee.AGENCE, site_origine="DLA")


class SynchronisationCloturesJourneeTests(SimpleTestCase):
    """Deux agences hors ligne remontent leur clôture au siège sans écrasement ni doublon."""

    def test_deux_agences_et_le_siege_cloturent_la_meme_journee(self):
        with tempfile.TemporaryDirectory() as travail:
            siege, dla = _installer(travail)
            yde = Dossier(travail, "yaounde")
            yde.creer()
            siege.manage("echanges", "agence", "--code", "YDE", "--nom", "Agence de Yaoundé", "--ville", "Yaoundé")
            installation = lots_de(siege.manage(
                "echanges", "installation", "--agence", "YDE", "--dossier", travail))[0]
            yde.manage("echanges", "installer", installation)

            def fermer(dossier, code, nom):
                script = """
import datetime, json
from django.contrib.auth import get_user_model
from apps.echanges.models import Evenement
from apps.transport.models_caisse import cloturer_journee
u = get_user_model().objects.create_user("chef-{code}", password="Mot-fictif-2026")
u.first_name = "{nom}"
u.save(update_fields=["first_name"])
c = cloturer_journee(datetime.date(2026, 11, 30), "AGENCE", u, "Clôture {code}")
print(json.dumps({{"uid": str(c.uid), "auteur": c.cloture_par_nom,
                  "evenements": Evenement.objects.filter(type="cloture_journee", objet_uid=c.uid).count()}}))
"""
                return dossier.py(script.format(code=code, nom=nom))

            dla_cloture = fermer(dla, "DLA", "Chef Douala")
            yde_cloture = fermer(yde, "YDE", "Chef Yaoundé")
            self.assertEqual(dla_cloture["evenements"], 1)
            self.assertEqual(yde_cloture["evenements"], 1)

            boite = Path(travail) / "boite"
            sync = ("echanges", "synchroniser", "--dossier-partage", str(boite))
            dla.manage(*sync)
            yde.manage(*sync)
            depots = sorted((boite / "SIEGE").glob("*.erpx.chiffre"))
            self.assertEqual(len(depots), 2)
            copies = [(f.name, f.read_bytes()) for f in depots]

            bilan = siege.manage(*sync)
            self.assertIn("2 lot(s) reçu(s)", bilan)
            for nom, octets in copies:
                (boite / "SIEGE" / nom).write_bytes(octets)
            siege.manage(*sync)  # rejeu des mêmes lots chiffrés : aucun doublon métier

            def lire_clotures():
                return siege.py("""
import datetime, json
from apps.transport.models_caisse import ClotureJournee
qs = ClotureJournee.objects.filter(date=datetime.date(2026, 11, 30), perimetre="AGENCE")
print(json.dumps([{"site": c.site_origine, "uid": str(c.uid), "auteur": c.cloture_par_nom,
                   "utilisateur_local": c.cloture_par_id} for c in qs.order_by("site_origine")]))
""")

            recues = lire_clotures()
            self.assertEqual({c["site"] for c in recues}, {"DLA", "YDE"})
            self.assertEqual({c["uid"] for c in recues}, {dla_cloture["uid"], yde_cloture["uid"]})
            self.assertEqual({c["auteur"] for c in recues}, {"Chef Douala", "Chef Yaoundé"})
            self.assertTrue(all(c["utilisateur_local"] is None for c in recues))

            siege_cloture = fermer(siege, "SIEGE", "Chef Siège")
            self.assertEqual(siege_cloture["evenements"], 1)
            recues = lire_clotures()
            self.assertEqual({c["site"] for c in recues}, {"", "DLA", "YDE"})
            self.assertEqual(len(recues), 3)

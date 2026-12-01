import datetime
import io
import json
import uuid
import zipfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.core.models import Sequence
from apps.echanges import lots
from apps.echanges.models import Evenement, EvenementRecu, LotEmis, LotRecu
from apps.transport.models_caisse import ClotureJournee, cloturer_journee


class ClotureJourneeEchangesTests(TestCase):
    """Clôtures d'agence transmises au siège, séquencées, idempotentes et jamais relayées."""

    @classmethod
    def setUpTestData(cls):
        call_command("init_erp", "--activite", "transport", verbosity=0)

    def setUp(self):
        self.siege = lots.configurer_siege("SIEGE", "Siège")
        self.dla = lots.ajouter_agence("DLA", "Agence de Douala", "Douala")
        self.yde = lots.ajouter_agence("YDE", "Agence de Yaoundé", "Yaoundé")
        EvenementRecu.objects.all().delete()
        LotRecu.objects.all().delete()
        LotEmis.objects.all().delete()
        Evenement.objects.all().delete()
        Sequence.objects.filter(code="ECHANGES", annee=0).update(dernier_numero=0)
        self.admin = get_user_model().objects.create_superuser("admin", "", "x")
        self.chef = get_user_model().objects.create_user("chef-dla", password="x")

    def _publier_et_exporter(self, jour):
        with mock.patch("apps.echanges.publication.site_local", return_value=self.dla):
            source = cloturer_journee(jour, ClotureJournee.AGENCE, self.chef, "Fin de journée")
        evenement = Evenement.objects.get(type="cloture_journee", objet_uid=source.uid)
        with mock.patch("apps.echanges.lots.site_local", return_value=self.dla):
            _, paquet = lots.exporter(self.siege)
        return source, evenement, paquet

    def _importer_au_siege(self, paquet):
        with mock.patch("apps.echanges.lots.site_local", return_value=self.siege):
            return lots.importer(paquet, "cloture-dla.erpx")

    def _rapport_agence(self, jour):
        self.client.force_login(self.admin)
        with mock.patch("apps.echanges.publication.site_local", return_value=self.siege):
            return self.client.get(
                reverse("transport:rapport_journalier_imprimer"),
                {"date": jour.isoformat(), "agence": self.dla.code},
            )

    def test_cloture_recue_une_fois_et_jamais_relayee(self):
        jour = datetime.date(2026, 12, 1)
        source, evenement, paquet = self._publier_et_exporter(jour)
        self.assertEqual(evenement.payload["auteur"], "chef-dla")
        self.assertEqual(evenement.date_metier, jour)

        # La base du siège ne contient pas la ligne source : elle ne reçoit que le lot signé.
        source.delete()
        rapport = self._importer_au_siege(paquet)
        self.assertEqual(rapport.integres, 1)
        distante = ClotureJournee.objects.get(uid=evenement.objet_uid, site_origine=self.dla.code)
        self.assertEqual(distante.auteur_affiche, "chef-dla")
        self.assertEqual(distante.commentaire, "Fin de journée")
        self.assertEqual(distante.cloture_le, source.cloture_le)
        self.assertEqual(distante.anomalies, evenement.payload["anomalies"])
        self.dla.refresh_from_db()
        self.assertEqual(self.dla.sequence_integree, evenement.sequence)

        # Une clôture du siège et celle de Douala peuvent coexister à la même date.
        with mock.patch("apps.echanges.publication.site_local", return_value=self.siege):
            locale = cloturer_journee(jour, ClotureJournee.AGENCE, self.admin, "Clôture du siège")
        yaounde = ClotureJournee.objects.create(
            date=jour, perimetre=ClotureJournee.AGENCE, site_origine=self.yde.code, auteur_origine="chef-yde"
        )
        self.assertNotEqual(locale.uid, distante.uid)
        self.assertEqual(ClotureJournee.objects.filter(date=jour, perimetre=ClotureJournee.AGENCE).count(), 3)

        page = self._rapport_agence(jour)
        self.assertEqual(page.status_code, 200)
        self.assertIn("CENTRALISÉ", page.context["etat"])
        self.assertIn("chef-dla", page.context["etat"])

        # Le siège ne republie ni sa propre clôture ni celle reçue de Douala aux autres agences.
        Evenement.objects.all().delete()
        with mock.patch("apps.echanges.lots.site_local", return_value=self.siege):
            _, lot_vers_yde = lots.exporter(self.yde)
        with zipfile.ZipFile(io.BytesIO(lot_vers_yde)) as archive:
            evenements = [json.loads(ligne) for ligne in archive.read("events.jsonl").decode("utf-8").splitlines() if ligne]
        self.assertFalse(any(e["type"] == "cloture_journee" for e in evenements))
        self.assertEqual(yaounde.site_origine, self.yde.code)

        # Le rejeu du lot initial est sans effet sur les clôtures déjà intégrées.
        rejeu = self._importer_au_siege(paquet)
        self.assertTrue(rejeu.deja_recu)
        self.assertEqual(ClotureJournee.objects.filter(date=jour, perimetre=ClotureJournee.AGENCE).count(), 3)

    def test_cloture_reste_non_centralisee_si_un_fait_precedent_est_rejete(self):
        jour = datetime.date(2026, 12, 1)
        sequence, _ = Sequence.objects.get_or_create(code="ECHANGES", annee=0)
        sequence.dernier_numero = 1
        sequence.save(update_fields=["dernier_numero"])
        Evenement.objects.create(
            sequence=1, type="depart", objet_uid=uuid.uuid4(), payload={"uid": str(uuid.uuid4())}
        )
        source, evenement, paquet = self._publier_et_exporter(jour)
        self.assertEqual(evenement.sequence, 2)
        source.delete()

        rapport = self._importer_au_siege(paquet)
        self.assertEqual(rapport.rejets, 1)
        self.assertEqual(rapport.attente, 1)
        self.assertFalse(ClotureJournee.objects.filter(uid=evenement.objet_uid, site_origine=self.dla.code).exists())
        recue = EvenementRecu.objects.get(site_origine=self.dla, type="cloture_journee")
        rejetee = EvenementRecu.objects.get(site_origine=self.dla, type="depart")
        self.assertEqual(recue.statut, EvenementRecu.ATTENTE)
        self.assertEqual(rejetee.statut, EvenementRecu.REJET)

        page = self._rapport_agence(jour)
        self.assertEqual(page.status_code, 200)
        self.assertIn("intégration en attente", page.context["etat"])
        self.assertNotIn("CENTRALISÉ", page.context["etat"])

"""Magasin : pièces, pneus, lubrifiants, fournitures de bureau, emballages (carton, ruban adhésif).

À l'achat, chaque ligne dit sa destination :
  - STOCK         : l'article entre au magasin (actif)          D 33x stock / C 401 fournisseur ou caisse
                    à l'utilisation, une sortie le fait passer en charge (au coût moyen pondéré) :
                                                                 D charge (sur le véhicule s'il y en a un) / C 33x stock
  - VEHICULE      : acheté pour un véhicule précis               D charge sur ce véhicule / C 401 ou caisse
  - IMMOBILISATION: matériel durable (imprimante, outillage)     D compte d'immobilisation (classe 2) / C 401 ou caisse
Un achat n'est donc jamais une charge tant qu'il est en stock ; une sortie n'est jamais un second achat.
Comptes proposés par catégorie, modifiables par article : à valider par l'expert-comptable.
"""
import calendar
import copy
import uuid
from datetime import date, timedelta
from decimal import InvalidOperation, ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import Sequence

from .validation import relire_piece

ZERO = Decimal("0")


def _compte(numero, intitule):
    from apps.comptabilite.models import Compte

    return Compte.objects.get_or_create(numero=numero, defaults={"intitule": intitule})[0]


def _arrondi(v):
    return Decimal(v).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


class ArticleMagasin(models.Model):
    PIECE, PNEU, LUBRIFIANT, BUREAU, EMBALLAGE, AUTRE = "PIECE", "PNEU", "LUBRIFIANT", "BUREAU", "EMBALLAGE", "AUTRE"
    CATEGORIES = [(PIECE, "Pièce de rechange"), (PNEU, "Pneu"), (LUBRIFIANT, "Huile, lubrifiant"),
                  (BUREAU, "Fourniture de bureau"), (EMBALLAGE, "Emballage (carton, ruban adhésif, sac)"),
                  (AUTRE, "Autre fourniture")]
    STOCKS = {PIECE: ("338", "Autres approvisionnements (pièces, pneus, lubrifiants)"),
              PNEU: ("338", "Autres approvisionnements (pièces, pneus, lubrifiants)"),
              LUBRIFIANT: ("338", "Autres approvisionnements (pièces, pneus, lubrifiants)"),
              BUREAU: ("334", "Fournitures de bureau"), EMBALLAGE: ("335", "Emballages"),
              AUTRE: ("331", "Matières consommables")}
    CHARGES = {BUREAU: ("6047", "Fournitures de bureau"), EMBALLAGE: ("608", "Achats d'emballages"),
               AUTRE: ("6041", "Matières consommables")}            # pièces, pneus, lubrifiants : compte « pièces »

    code = models.CharField(max_length=30, unique=True)
    designation = models.CharField("Désignation", max_length=150)
    categorie = models.CharField("Catégorie", max_length=12, choices=CATEGORIES, default=PIECE)
    unite = models.CharField("Unité", max_length=20, default="pièce")
    compte_stock = models.ForeignKey("comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     verbose_name="Compte de stock", help_text="Vide : proposé selon la catégorie")
    compte_charge = models.ForeignKey("comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                      verbose_name="Compte de charge à l'utilisation", help_text="Vide : proposé selon la catégorie")
    quantite = models.DecimalField("En stock", max_digits=14, decimal_places=2, default=ZERO, editable=False)
    cout_moyen = models.DecimalField("Coût moyen pondéré", max_digits=14, decimal_places=2, default=ZERO, editable=False)
    seuil = models.DecimalField("Stock d'alerte", max_digits=14, decimal_places=2, default=ZERO)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ["categorie", "designation"]
        verbose_name = "Article du magasin"

    def __str__(self):
        return f"{self.code} - {self.designation}"

    def save(self, *args, **kwargs):
        from apps.transport.models import ParametresTransport

        if not self.compte_stock_id:
            self.compte_stock = _compte(*self.STOCKS[self.categorie])
        if not self.compte_charge_id:
            self.compte_charge = (_compte(*self.CHARGES[self.categorie]) if self.categorie in self.CHARGES
                                  else ParametresTransport.get().compte_pieces)
        super().save(*args, **kwargs)

    @property
    def valeur(self):
        return _arrondi(self.quantite * self.cout_moyen)

    @property
    def en_alerte(self):
        return self.seuil and self.quantite <= self.seuil


class AchatMagasin(models.Model):
    """Facture d'achat du magasin (pièces, fournitures, matériel), payée en caisse ou due au fournisseur."""

    BROUILLON, VALIDE = "BROUILLON", "VALIDE"
    STATUTS = [(BROUILLON, "En préparation"), (VALIDE, "Validé (comptabilisé)")]
    ESPECES, COMPTE = "ESPECES", "COMPTE"
    PAIEMENTS = [(ESPECES, "Payé en caisse"), (COMPTE, "En compte fournisseur (à payer)")]

    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    numero = models.CharField(max_length=30, unique=True, blank=True)
    date = models.DateField(default=timezone.localdate)
    fournisseur = models.ForeignKey("commercial.Tiers", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    facture = models.CharField("N° de facture du fournisseur", max_length=60, blank=True)
    paiement = models.CharField(max_length=10, choices=PAIEMENTS, default=COMPTE)
    caisse = models.ForeignKey("comptabilite.Journal", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                               limit_choices_to={"type_journal": "TRESORERIE"})
    statut = models.CharField(max_length=10, choices=STATUTS, default=BROUILLON)
    ecriture = models.OneToOneField("comptabilite.Ecriture", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-numero"]
        verbose_name = "Achat du magasin"

    def __str__(self):
        return f"{self.numero} {self.fournisseur or ''}"

    def save(self, *args, **kwargs):
        self.numero = self.numero or Sequence.piece("ACM", self.date.year)
        super().save(*args, **kwargs)

    @property
    def total(self):
        return sum((l.montant for l in self.lignes.all()), ZERO)

    @transaction.atomic
    def valider(self, utilisateur=None):
        from apps.comptabilite.models import Journal
        from apps.comptabilite.services import creer_ecriture

        relire_piece(self, "Cet achat", requis=True)
        if self.statut != self.BROUILLON or self.ecriture_id:
            raise ValidationError("Cet achat est déjà validé.")
        lignes = list(self.lignes.select_related("article", "vehicule", "compte"))
        if not lignes:
            raise ValidationError("Ajoutez les lignes de l'achat.")
        if self.paiement == self.COMPTE:
            if self.fournisseur is None:
                raise ValidationError("Choisissez le fournisseur (achat en compte).")
            journal, contrepartie = Journal.objects.get(code="AC"), {"compte": self.fournisseur.get_compte_collectif(),
                                                                      "tiers": self.fournisseur}
        else:
            if self.caisse is None or not self.caisse.compte_tresorerie_id:
                raise ValidationError("Choisissez la caisse qui paie.")
            journal, contrepartie = self.caisse, {"compte": self.caisse.compte_tresorerie}
        debits = []
        immobilisations = []
        for l in lignes:
            l.controler()
            if l.destination == LigneAchatMagasin.STOCK:
                debits.append({"compte": l.article.compte_stock, "debit": l.montant, "libelle": f"Entrée {l.article.designation}"})
                a = ArticleMagasin.objects.select_for_update().get(pk=l.article_id)
                total = a.quantite + l.quantite                        # coût moyen pondéré
                a.cout_moyen = ((a.quantite * a.cout_moyen + l.montant) / total) if total > 0 else l.prix_unitaire
                a.quantite = total
                a.save(update_fields=["quantite", "cout_moyen"])
                MouvementMagasin.objects.create(article=a, date=self.date, sens=MouvementMagasin.ENTREE, quantite=l.quantite,
                                                cout_unitaire=l.prix_unitaire, montant=l.montant, achat=self,
                                                motif=f"Achat {self.numero}")
            elif l.destination == LigneAchatMagasin.VEHICULE:
                compte = l.compte or (l.article.compte_charge if l.article_id else _charge_pieces())
                debits.append({"compte": compte, "debit": l.montant, "vehicule": l.vehicule, "section": l.vehicule.section,
                               "libelle": f"{l.libelle()} pour {l.vehicule.immatriculation}"})
            elif l.destination == LigneAchatMagasin.IMMOBILISATION:
                compte = l.compte
                debits.append({"compte": compte, "debit": l.montant,
                               "libelle": f"Immobilisation {l.libelle()}"})
                immobilisations.append((l, compte))
            else:
                raise ValidationError(f"Destination d'achat inconnue : {l.destination}.")
        total = sum((d["debit"] for d in debits), ZERO)
        self.ecriture = creer_ecriture(journal, self.date, f"Achat {self.numero} {self.fournisseur or ''} {self.facture}".strip()[:200],
                                       debits + [{**contrepartie, "credit": total}], reference=self.facture or self.numero,
                                       origine=self.numero)
        self.statut, self.cree_par = self.VALIDE, self.cree_par or utilisateur
        self.save(update_fields=["ecriture", "statut", "cree_par"])
        for ligne, compte in immobilisations:
            enregistrer_acquisition(ligne, self.date, ligne.montant, compte, self.ecriture, self.cree_par)
        return self


def _charge_pieces():
    from apps.transport.models import ParametresTransport

    return ParametresTransport.get().compte_pieces


class LigneAchatMagasin(models.Model):
    STOCK, VEHICULE, IMMOBILISATION = "STOCK", "VEHICULE", "IMMOBILISATION"
    DESTINATIONS = [(STOCK, "Pour le stock du magasin"), (VEHICULE, "Pour un véhicule précis (charge directe)"),
                    (IMMOBILISATION, "Matériel durable (immobilisation)")]

    achat = models.ForeignKey(AchatMagasin, on_delete=models.CASCADE, related_name="lignes")
    destination = models.CharField(max_length=15, choices=DESTINATIONS, default=STOCK)
    article = models.ForeignKey(ArticleMagasin, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    designation = models.CharField("Désignation", max_length=150, blank=True, help_text="Sans article : matériel, pièce unique…")
    quantite = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("1"))
    prix_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    vehicule = models.ForeignKey("transport.Vehicule", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    compte = models.ForeignKey("comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                               help_text="Immobilisation : compte de classe 2 ; achat direct : compte de charge (vide : celui de l'article)")

    class Meta:
        ordering = ["pk"]

    @property
    def montant(self):
        return _arrondi(Decimal(self.quantite) * Decimal(self.prix_unitaire))

    def libelle(self):
        return self.article.designation if self.article_id else self.designation

    def controler(self):
        if self.quantite <= 0 or self.prix_unitaire < 0:
            raise ValidationError("Quantité et prix doivent être positifs.")
        if self.destination == self.STOCK and not self.article_id:
            raise ValidationError("Une entrée en stock porte sur un article du magasin.")
        if self.destination == self.VEHICULE and not self.vehicule_id:
            raise ValidationError(f"{self.libelle()} : choisissez le véhicule.")
        if self.destination == self.IMMOBILISATION:
            if not self.compte_id:
                raise ValidationError("Choisissez un compte d'immobilisation actif de classe 2.")
            if not self.compte.actif or self.compte.classe != 2:
                raise ValidationError("Le compte d'une immobilisation doit être actif et appartenir à la classe 2.")
        if not self.libelle():
            raise ValidationError("Indiquez l'article ou la désignation.")


class MouvementMagasin(models.Model):
    ENTREE, SORTIE = "ENTREE", "SORTIE"
    SENS = [(ENTREE, "Entrée"), (SORTIE, "Sortie")]

    article = models.ForeignKey(ArticleMagasin, on_delete=models.PROTECT, related_name="mouvements")
    date = models.DateField(default=timezone.localdate)
    sens = models.CharField(max_length=6, choices=SENS)
    quantite = models.DecimalField(max_digits=14, decimal_places=2)
    cout_unitaire = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    montant = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    vehicule = models.ForeignKey("transport.Vehicule", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    ordre = models.ForeignKey("garage.OrdreReparation", null=True, blank=True, on_delete=models.PROTECT, related_name="sorties")
    achat = models.ForeignKey(AchatMagasin, null=True, blank=True, on_delete=models.PROTECT, related_name="mouvements")
    motif = models.CharField(max_length=150, blank=True)
    ecriture = models.OneToOneField("comptabilite.Ecriture", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name = "Mouvement du magasin"


@transaction.atomic
def sortir(article, quantite, vehicule=None, motif="", date=None, ordre=None, utilisateur=None):
    """Utilisation d'un article du stock : il passe en charge (sur le véhicule s'il y en a un) au coût moyen."""
    from apps.comptabilite.models import Journal
    from apps.comptabilite.services import creer_ecriture

    quantite = Decimal(quantite)
    if quantite <= 0:
        raise ValidationError("La quantité doit être positive.")
    a = ArticleMagasin.objects.select_for_update().get(pk=article.pk)
    from .models_pneus import Pneu

    reserves = Pneu.objects.filter(article=a, statut=Pneu.STOCK, comptabilise=False).count()
    disponible = max(Decimal("0"), a.quantite - Decimal(reserves))
    if quantite > disponible:
        if reserves:
            raise ValidationError(
                f"{a.designation} : {disponible.normalize()} en stock libre "
                f"({reserves} pneu(s) réservé(s)), sortie de {quantite.normalize()} impossible."
            )
        raise ValidationError(f"{a.designation} : {a.quantite.normalize()} en stock, sortie de {quantite.normalize()} impossible.")
    montant = _arrondi(quantite * a.cout_moyen)
    date = date or timezone.localdate()
    m = MouvementMagasin.objects.create(article=a, date=date, sens=MouvementMagasin.SORTIE, quantite=quantite,
                                        cout_unitaire=a.cout_moyen, montant=montant, vehicule=vehicule, ordre=ordre,
                                        motif=motif or (f"Réparation {ordre.numero}" if ordre else ""), cree_par=utilisateur)
    if montant:
        charge = {"compte": a.compte_charge, "debit": montant}
        if vehicule is not None:
            charge.update(vehicule=vehicule, section=vehicule.section)
        m.ecriture = creer_ecriture(Journal.objects.get(code="OD"), date,
                                    f"Sortie magasin {a.designation} x{quantite.normalize()}"
                                    + (f" pour {vehicule.immatriculation}" if vehicule else ""),
                                    [charge, {"compte": a.compte_stock, "credit": montant}],
                                    reference=ordre.numero if ordre else f"SM{m.pk}", origine=ordre.numero if ordre else "")
        m.save(update_fields=["ecriture"])
    a.quantite -= quantite
    a.save(update_fields=["quantite"])
    return m



class Immobilisation(models.Model):
    """Fiche d'un bien durable, liée à son achat lorsque celui-ci vient du magasin."""

    LINEAIRE, SOFTY, UNITE_OEUVRE = "LINEAIRE", "SOFTY", "UNITE_OEUVRE"
    MODES_AMORTISSEMENT = [
        (LINEAIRE, "Linéaire au prorata des jours"),
        (SOFTY, "Dégressif à taux décroissant (SOFTY)"),
        (UNITE_OEUVRE, "Unités d'œuvre / unités de production"),
    ]

    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    site_origine = models.CharField(max_length=10, blank=True, editable=False)
    numero = models.CharField(max_length=30, unique=True, blank=True)
    designation = models.CharField("Désignation", max_length=150)
    reference_serie = models.CharField("Référence / numéro de série", max_length=100, blank=True)
    emplacement = models.CharField(max_length=100, blank=True)
    date_acquisition = models.DateField()
    date_mise_en_service = models.DateField(null=True, blank=True)
    reprise_sage_a_rapprocher = models.BooleanField(
        "Reprise Sage à rapprocher", default=False, editable=False,
    )
    valeur_origine = models.DecimalField("Valeur d'origine (FCFA)", max_digits=14, decimal_places=0)
    valeur_residuelle = models.DecimalField("Valeur résiduelle (FCFA)", max_digits=14, decimal_places=0, default=ZERO)
    duree_mois = models.PositiveIntegerField("Durée d'utilisation (mois)", null=True, blank=True)
    mode_amortissement = models.CharField(
        "Mode d'amortissement", max_length=16, choices=MODES_AMORTISSEMENT, default=LINEAIRE,
    )
    unite_oeuvre_libelle = models.CharField("Unité d'œuvre", max_length=30, blank=True)
    unites_oeuvre_prevues = models.DecimalField(
        "Total d'unités d'œuvre prévues", max_digits=18, decimal_places=3, null=True, blank=True,
    )
    compte_immobilisation = models.ForeignKey(
        "comptabilite.Compte", on_delete=models.PROTECT, related_name="+",
        verbose_name="Compte d'immobilisation (classe 2)",
    )
    compte_amortissement = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="Compte d'amortissement cumulé (classe 28)",
    )
    compte_dotation = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="Compte de dotation (classe 68)",
    )
    journal = models.ForeignKey(
        "comptabilite.Journal", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        limit_choices_to={"type_journal": "OD"}, verbose_name="Journal de dotation",
    )
    vehicule = models.ForeignKey(
        "transport.Vehicule", null=True, blank=True, on_delete=models.PROTECT, related_name="immobilisations",
    )
    immobilisation_principale = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT,
        related_name="immobilisations_rattachees",
        verbose_name="Immobilisation principale (rattachement Sage)",
    )
    ligne_achat = models.OneToOneField(
        "garage.LigneAchatMagasin", null=True, blank=True, on_delete=models.PROTECT,
        related_name="fiche_immobilisation",
    )
    ecriture_acquisition = models.ForeignKey(
        "comptabilite.Ecriture", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_le = models.DateTimeField(auto_now_add=True)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date_acquisition", "numero"]
        verbose_name = "Immobilisation"
        verbose_name_plural = "Fichier des immobilisations"

    def __str__(self):
        return f"{self.numero} — {self.designation}"

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = Sequence.piece("IMM", self.date_acquisition.year)
        super().save(*args, **kwargs)

    def clean(self):
        erreurs = {}
        if self.pk and self.immobilisation_principale_id == self.pk:
            erreurs["immobilisation_principale"] = "Une immobilisation ne peut pas être rattachée à elle-même."
        if self.valeur_origine is not None and self.valeur_origine <= ZERO:
            erreurs["valeur_origine"] = "La valeur d'origine doit être strictement positive."
        if self.valeur_residuelle is not None and self.valeur_residuelle < ZERO:
            erreurs["valeur_residuelle"] = "La valeur résiduelle ne peut pas être négative."
        if (self.valeur_origine is not None and self.valeur_residuelle is not None
                and self.valeur_residuelle > self.valeur_origine):
            erreurs["valeur_residuelle"] = "La valeur résiduelle ne peut dépasser la valeur d'origine."
        if self.date_mise_en_service and self.date_mise_en_service < self.date_acquisition:
            erreurs["date_mise_en_service"] = "La mise en service ne peut précéder l'acquisition."
        if self.duree_mois is not None and self.duree_mois <= 0:
            erreurs["duree_mois"] = "La durée doit être strictement positive."
        if self.mode_amortissement not in dict(self.MODES_AMORTISSEMENT):
            erreurs["mode_amortissement"] = "Choisissez un mode d'amortissement reconnu."
        if (self.mode_amortissement == self.SOFTY and self.duree_mois
                and self.duree_mois % 12):
            erreurs["duree_mois"] = (
                "La méthode SOFTY exige une durée entière en années (multiple de 12 mois)."
            )
        if self.mode_amortissement == self.UNITE_OEUVRE:
            if not self.unite_oeuvre_libelle.strip():
                erreurs["unite_oeuvre_libelle"] = "Indiquez le libellé de l'unité d'œuvre (km, heure, unité produite…)."
            if self.unites_oeuvre_prevues is None or self.unites_oeuvre_prevues <= ZERO:
                erreurs["unites_oeuvre_prevues"] = "Le total d'unités d'œuvre prévues doit être strictement positif."
        elif self.unite_oeuvre_libelle or self.unites_oeuvre_prevues is not None:
            erreurs["mode_amortissement"] = "Les paramètres d'unités d'œuvre ne s'appliquent qu'à cette méthode."
        if self.compte_immobilisation_id and (not self.compte_immobilisation.actif or self.compte_immobilisation.classe != 2):
            erreurs["compte_immobilisation"] = "Le compte d'immobilisation doit être actif et appartenir à la classe 2."
        if self.compte_amortissement_id and (not self.compte_amortissement.actif or not self.compte_amortissement.numero.startswith("28")):
            erreurs["compte_amortissement"] = "Le compte d'amortissement cumulé doit être actif et commencer par 28."
        if self.compte_dotation_id and (not self.compte_dotation.actif or not self.compte_dotation.numero.startswith("68")):
            erreurs["compte_dotation"] = "Le compte de dotation doit être actif et commencer par 68."
        if self.journal_id and self.journal.type_journal != "OD":
            erreurs["journal"] = "Les dotations doivent être passées dans un journal d'opérations diverses."
        # La date de mise en service est une donnée patrimoniale, même sans amortissement actif.
        configuration = any((
            self.duree_mois, self.compte_amortissement_id,
            self.compte_dotation_id, self.journal_id,
            self.mode_amortissement != self.LINEAIRE,
            self.unite_oeuvre_libelle, self.unites_oeuvre_prevues,
        ))
        if configuration and not all((
            self.date_mise_en_service, self.duree_mois, self.compte_amortissement_id,
            self.compte_dotation_id, self.journal_id,
        )):
            erreurs["duree_mois"] = (
                "Pour amortir le bien, renseignez ensemble la mise en service, la durée, "
                "les comptes 28 et 68 et le journal OD."
            )
        if erreurs:
            raise ValidationError(erreurs)

    @property
    def amortissements_cumules(self):
        return sum((d.montant for d in self.dotations.all()), ZERO)

    @property
    def depreciations_cumulees(self):
        derniere = self.ajustements_depreciation.order_by("-date_evaluation", "-pk").first()
        return derniere.solde_apres if derniere else ZERO

    @property
    def unites_oeuvre_cumulees(self):
        return sum((d.unites_oeuvre_consommees or ZERO for d in self.dotations.all()), ZERO)

    @property
    def unites_oeuvre_restantes(self):
        if self.mode_amortissement != self.UNITE_OEUVRE or self.unites_oeuvre_prevues is None:
            return None
        return max(ZERO, self.unites_oeuvre_prevues - self.unites_oeuvre_cumulees)

    @property
    def valeur_nette_comptable(self):
        return max(ZERO, self.valeur_origine - self.amortissements_cumules - self.depreciations_cumulees)


class DotationAmortissement(models.Model):
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name="dotations")
    date_debut = models.DateField()
    date_fin = models.DateField("Fin de période (incluse)")
    montant = models.DecimalField(max_digits=14, decimal_places=0)
    unites_oeuvre_consommees = models.DecimalField(
        "Unités d'œuvre consommées", max_digits=18, decimal_places=3, null=True, blank=True,
    )
    ecriture = models.OneToOneField("comptabilite.Ecriture", on_delete=models.PROTECT, related_name="+")
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date_debut", "pk"]
        verbose_name = "Dotation d'amortissement"
        verbose_name_plural = "Dotations d'amortissement"
        constraints = [
            models.UniqueConstraint(
                fields=["immobilisation", "date_debut", "date_fin"],
                name="garage_immob_periode_uq",
            ),
        ]

    def __str__(self):
        return f"{self.immobilisation.numero} — {self.date_debut:%d/%m/%Y} au {self.date_fin:%d/%m/%Y}"

    def clean(self):
        erreurs = {}
        if self.date_fin < self.date_debut:
            erreurs["date_fin"] = "La fin de période précède son début."
        if self.montant <= ZERO:
            erreurs["montant"] = "Une dotation comptabilisée doit être positive."
        if self.immobilisation_id:
            mode = self.immobilisation.mode_amortissement
            if mode == Immobilisation.UNITE_OEUVRE:
                if self.unites_oeuvre_consommees is None or self.unites_oeuvre_consommees <= ZERO:
                    erreurs["unites_oeuvre_consommees"] = "Les unités consommées doivent être strictement positives."
            elif self.unites_oeuvre_consommees is not None:
                erreurs["unites_oeuvre_consommees"] = "Les unités consommées ne concernent que la méthode par unités d'œuvre."
        if erreurs:
            raise ValidationError(erreurs)




class AjustementDepreciationImmobilisation(models.Model):
    """Historique des dotations et reprises de dépréciation d'un actif immobilisé."""

    DOTATION, REPRISE = "DOTATION", "REPRISE"
    MOUVEMENTS = [(DOTATION, "Dotation"), (REPRISE, "Reprise")]
    EXPLOITATION, HAO = "EXPLOITATION", "HAO"
    MODES = [
        (EXPLOITATION, "Exploitation — 6914 / 7914"),
        (HAO, "Hors activités ordinaires — 853 / 863"),
    ]

    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name="ajustements_depreciation")
    date_evaluation = models.DateField()
    valeur_actuelle = models.DecimalField(max_digits=14, decimal_places=0)
    valeur_comptable_avant = models.DecimalField(max_digits=14, decimal_places=0)
    solde_avant = models.DecimalField(max_digits=14, decimal_places=0)
    solde_apres = models.DecimalField(max_digits=14, decimal_places=0)
    montant = models.DecimalField(max_digits=14, decimal_places=0)
    mouvement = models.CharField(max_length=10, choices=MOUVEMENTS)
    mode_comptable = models.CharField(max_length=12, choices=MODES)
    motif = models.CharField(max_length=200)
    compte_depreciation = models.ForeignKey("comptabilite.Compte", on_delete=models.PROTECT, related_name="+")
    compte_resultat = models.ForeignKey("comptabilite.Compte", on_delete=models.PROTECT, related_name="+")
    journal = models.ForeignKey(
        "comptabilite.Journal", on_delete=models.PROTECT, related_name="+",
        limit_choices_to={"type_journal": "OD"},
    )
    ecriture = models.OneToOneField("comptabilite.Ecriture", on_delete=models.PROTECT, related_name="+")
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date_evaluation", "pk"]
        verbose_name = "Ajustement de dépréciation"
        verbose_name_plural = "Ajustements de dépréciation"
        indexes = [models.Index(fields=["immobilisation", "date_evaluation"], name="garage_dep_immob_date_idx")]

    def __str__(self):
        return f"{self.immobilisation.numero} — {self.get_mouvement_display()} du {self.date_evaluation:%d/%m/%Y}"

    def clean(self):
        erreurs = {}
        if self.immobilisation_id and self.date_evaluation < self.immobilisation.date_acquisition:
            erreurs["date_evaluation"] = "L'évaluation ne peut précéder l'acquisition."
        if self.valeur_actuelle < ZERO or self.valeur_comptable_avant < ZERO:
            erreurs["valeur_actuelle"] = "Les valeurs d'évaluation ne peuvent pas être négatives."
        if self.solde_avant < ZERO or self.solde_apres < ZERO or self.montant <= ZERO:
            erreurs["montant"] = "Le mouvement et les soldes de dépréciation doivent être positifs."
        if self.solde_apres > self.valeur_comptable_avant:
            erreurs["solde_apres"] = "La dépréciation ne peut dépasser la valeur comptable avant dépréciation."
        if self.mouvement == self.DOTATION and self.solde_apres != self.solde_avant + self.montant:
            erreurs["solde_apres"] = "Le solde après dotation doit intégrer le montant comptabilisé."
        elif self.mouvement == self.REPRISE and self.solde_apres != self.solde_avant - self.montant:
            erreurs["montant"] = "La reprise ne peut dépasser le solde de dépréciation existant."
        if self.mouvement not in (self.DOTATION, self.REPRISE):
            erreurs["mouvement"] = "Choisissez une dotation ou une reprise."
        if self.mode_comptable not in (self.EXPLOITATION, self.HAO):
            erreurs["mode_comptable"] = "Choisissez le régime exploitation ou HAO."
        if self.compte_depreciation_id and (
            not self.compte_depreciation.actif or not self.compte_depreciation.numero.startswith("29")
        ):
            erreurs["compte_depreciation"] = "Le compte de dépréciation doit être actif et commencer par 29."
        prefixes = {
            (self.EXPLOITATION, self.DOTATION): "6914",
            (self.EXPLOITATION, self.REPRISE): "7914",
            (self.HAO, self.DOTATION): "853",
            (self.HAO, self.REPRISE): "863",
        }
        prefixe = prefixes.get((self.mode_comptable, self.mouvement))
        if self.compte_resultat_id and (
            not self.compte_resultat.actif or not prefixe or not self.compte_resultat.numero.startswith(prefixe)
        ):
            erreurs["compte_resultat"] = f"Le compte de résultat doit être actif et commencer par {prefixe or 'un préfixe autorisé'}."
        if self.journal_id and self.journal.type_journal != "OD":
            erreurs["journal"] = "Les ajustements de dépréciation doivent passer dans un journal OD."
        if not self.motif.strip():
            erreurs["motif"] = "Indiquez le motif ou la référence du dossier d'évaluation."
        if erreurs:
            raise ValidationError(erreurs)


@transaction.atomic
def comptabiliser_ajustement_depreciation(
    immobilisation, date_evaluation, valeur_actuelle, compte_depreciation,
    compte_resultat, journal, mode_comptable=None, motif="", utilisateur=None,
):
    """Ajuste le compte 29 à la différence entre valeur comptable et valeur actuelle."""
    from apps.comptabilite.models import Journal
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(immobilisation, "pk", immobilisation)
    fiche = Immobilisation.objects.select_for_update().select_related("vehicule").get(pk=pk)
    if fiche.reprise_sage_a_rapprocher:
        raise ValidationError(
            "Rapprochez les soldes d'ouverture 2/28/29 et les dépréciations Sage avant toute évaluation comptable."
        )
    affectation_remploi = AffectationPlusValueReinvestissement.objects.select_for_update().filter(
        immobilisation_nouvelle=fiche,
    ).first()
    if affectation_remploi and affectation_remploi.solde > ZERO:
        raise ValidationError(
            "Une plus-value à réinvestir est encore reprise au rythme des amortissements : "
            "la dépréciation de ce bien exige une régularisation fiscale préalable."
        )
    if date_evaluation < fiche.date_acquisition:
        raise ValidationError("La date d'évaluation ne peut précéder l'acquisition.")
    if date_evaluation > timezone.localdate():
        raise ValidationError("La date d'évaluation ne peut pas être future.")
    sortie = SortieImmobilisation.objects.filter(immobilisation=fiche).first()
    if sortie and (sortie.ecriture_sortie_id or date_evaluation > sortie.date_sortie):
        raise ValidationError("Une immobilisation sortie ou arrivée à sa date de sortie ne peut plus être dépréciée.")
    if fiche.date_mise_en_service and date_evaluation < fiche.date_mise_en_service:
        raise ValidationError("L'évaluation ne peut précéder la mise en service.")

    valeur_actuelle = _arrondir_fcfa(Decimal(str(valeur_actuelle)))
    if valeur_actuelle < ZERO:
        raise ValidationError("La valeur actuelle ne peut pas être négative.")
    if fiche.dotations.filter(date_fin__gt=date_evaluation).exists():
        raise ValidationError("Une dotation postérieure à l'évaluation existe déjà ; reprenez la chronologie comptable.")

    dotations = fiche.dotations.filter(date_fin__lte=date_evaluation)
    amortissements = sum((d.montant for d in dotations), ZERO)
    if fiche.date_mise_en_service and fiche.duree_mois:
        fin_exclusive = date_fin_amortissement(fiche)
        date_attendue = min(date_evaluation, fin_exclusive - timedelta(days=1))
        # Une cession différée peut être évaluée/reprise le jour de sortie,
        # mais les dotations s'arrêtent à la veille de cette sortie.
        if sortie and not sortie.ecriture_sortie_id:
            date_attendue = min(date_attendue, sortie.date_sortie - timedelta(days=1))
        derniere_dotation = dotations.order_by("-date_fin", "-pk").first()
        if date_attendue >= fiche.date_mise_en_service and (
            not derniere_dotation or derniere_dotation.date_fin != date_attendue
        ):
            raise ValidationError(
                f"Comptabilisez les dotations jusqu'au {date_attendue:%d/%m/%Y} avant l'évaluation."
            )

    valeur_comptable = fiche.valeur_origine - amortissements
    if valeur_comptable < ZERO:
        raise ValidationError("Les amortissements dépassent la valeur d'origine.")

    derniere = fiche.ajustements_depreciation.order_by("-date_evaluation", "-pk").first()
    if derniere and date_evaluation < derniere.date_evaluation:
        raise ValidationError("Une évaluation ne peut être antérieure au dernier ajustement comptabilisé.")
    solde_avant = derniere.solde_apres if derniere else ZERO
    if solde_avant > ZERO and derniere:
        if derniere.mode_comptable != mode_comptable:
            raise ValidationError("Conservez le même régime comptable pour reprendre une dépréciation encore existante.")
        if derniere.compte_depreciation_id != getattr(compte_depreciation, "pk", None):
            raise ValidationError("Conservez le même compte 29 tant que son solde de dépréciation n'est pas nul.")

    # Une reprise ne peut jamais porter la VNC au-delà du plan initial
    # d'amortissement (SYSCOHADA, Guide d'application, Application 44).
    # Après une dépréciation, les dotations réelles sont plus faibles que celles
    # du plan initial : le plafond doit donc être calculé indépendamment de
    # l'historique des dépréciations, à la date d'évaluation incluse.
    valeur_comptable_plafond = valeur_comptable
    if fiche.date_mise_en_service and fiche.duree_mois:
        date_plafond = min(date_evaluation, date_fin_amortissement(fiche) - timedelta(days=1))
        # Pour une cession différée, la dépréciation/reprise peut être datée
        # du jour de sortie, mais aucune dotation n'est due ce jour-là.
        if sortie and not sortie.ecriture_sortie_id:
            date_plafond = min(date_plafond, sortie.date_sortie - timedelta(days=1))
        amortissements_plan_initial = _cumul_initial_sans_depreciation(
            fiche, date_plafond + timedelta(days=1),
        )
        valeur_comptable_plafond = max(
            fiche.valeur_residuelle,
            fiche.valeur_origine - amortissements_plan_initial,
        )
    valeur_cible = min(valeur_actuelle, valeur_comptable_plafond)
    solde_cible = max(ZERO, valeur_comptable - valeur_cible)
    ecart = solde_cible - solde_avant
    if ecart == ZERO:
        raise ValidationError("La valeur actuelle ne modifie pas le solde de dépréciation : aucune écriture à passer.")

    mouvement = AjustementDepreciationImmobilisation.DOTATION if ecart > ZERO else AjustementDepreciationImmobilisation.REPRISE
    montant = abs(ecart)
    if mode_comptable not in (
        AjustementDepreciationImmobilisation.EXPLOITATION,
        AjustementDepreciationImmobilisation.HAO,
    ):
        raise ValidationError("Choisissez le régime exploitation ou HAO.")
    prefixe_resultat = (
        ("6914" if mouvement == AjustementDepreciationImmobilisation.DOTATION else "7914")
        if mode_comptable == AjustementDepreciationImmobilisation.EXPLOITATION
        else ("853" if mouvement == AjustementDepreciationImmobilisation.DOTATION else "863")
    )
    if not compte_depreciation or not compte_depreciation.actif or not compte_depreciation.numero.startswith("29"):
        raise ValidationError("Choisissez un compte 29 actif pour la dépréciation.")
    if not compte_resultat or not compte_resultat.actif or not compte_resultat.numero.startswith(prefixe_resultat):
        raise ValidationError(f"Choisissez un compte actif commençant par {prefixe_resultat}.")
    if journal is None or journal.type_journal != Journal.TYPE_OD:
        raise ValidationError("Choisissez un journal OD.")
    motif = (motif or "").strip()
    if not motif:
        raise ValidationError("Indiquez le motif ou la référence du dossier d'évaluation.")

    axe = {"vehicule": fiche.vehicule, "section": fiche.vehicule.section} if fiche.vehicule_id else {}
    if mouvement == AjustementDepreciationImmobilisation.DOTATION:
        lignes = [
            {"compte": compte_resultat, "debit": montant, "libelle": f"Dépréciation {fiche.numero} {motif}"[:200], **axe},
            {"compte": compte_depreciation, "credit": montant},
        ]
    else:
        lignes = [
            {"compte": compte_depreciation, "debit": montant},
            {"compte": compte_resultat, "credit": montant, "libelle": f"Reprise dépréciation {fiche.numero} {motif}"[:200], **axe},
        ]
    rang = fiche.ajustements_depreciation.count() + 1
    ecriture = creer_ecriture(
        journal, date_evaluation,
        f"{'Dotation' if mouvement == AjustementDepreciationImmobilisation.DOTATION else 'Reprise'} dépréciation {fiche.numero}",
        lignes, reference=f"{fiche.numero}-{date_evaluation:%Y%m%d}-DP{rang}",
        origine=f"DP:{fiche.uid.hex}:{date_evaluation:%y%m%d}:{rang}",
    )
    ajustement = AjustementDepreciationImmobilisation(
        immobilisation=fiche, date_evaluation=date_evaluation,
        valeur_actuelle=valeur_actuelle, valeur_comptable_avant=valeur_comptable,
        solde_avant=solde_avant, solde_apres=solde_cible, montant=montant,
        mouvement=mouvement, mode_comptable=mode_comptable, motif=motif,
        compte_depreciation=compte_depreciation, compte_resultat=compte_resultat,
        journal=journal, ecriture=ecriture, cree_par=utilisateur,
    )
    ajustement.full_clean()
    ajustement.save()
    return ajustement


def ajouter_mois(jour, nombre):
    """Ajoute des mois calendaires en conservant le jour si le mois le permet."""
    index = jour.year * 12 + jour.month - 1 + nombre
    annee, mois_zero = divmod(index, 12)
    mois = mois_zero + 1
    return date(annee, mois, min(jour.day, calendar.monthrange(annee, mois)[1]))


def date_fin_amortissement(immobilisation):
    """Date de fin exclusive de la période d'utilisation."""
    if not immobilisation.date_mise_en_service or not immobilisation.duree_mois:
        raise ValidationError("Configurez la mise en service et la durée d'utilisation.")
    return ajouter_mois(immobilisation.date_mise_en_service, immobilisation.duree_mois)


def _arrondir_fcfa(montant):
    return Decimal(montant).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _cumul_softy_segment(immobilisation, base_segment, debut_segment, limite_segment):
    """Cumul SOFTY sur un segment, avec poids restants renormalisés après ajustement.

    Le plan initial applique les poids n, n-1, ..., 1 à la base amortissable
    constante (Guide SYSCOHADA, Application 13). Pour permettre les dotations
    mensuelles, l'annuité de chaque année d'utilisation est répartie au prorata
    des jours de cette année. Après une dépréciation/reprise, la base restante
    est répartie selon les poids SOFTY restant à courir.
    """
    debut = immobilisation.date_mise_en_service
    fin = date_fin_amortissement(immobilisation)
    nombre_annees = immobilisation.duree_mois // 12
    base_segment = Decimal(base_segment)
    limite = min(max(limite_segment, debut_segment), fin)
    if (nombre_annees <= 0 or base_segment <= ZERO
            or debut_segment >= fin or limite <= debut_segment):
        return ZERO

    periodes = []
    annee_courante = None
    for rang in range(1, nombre_annees + 1):
        debut_annee = ajouter_mois(debut, 12 * (rang - 1))
        fin_annee = ajouter_mois(debut, 12 * rang)
        periodes.append((rang, debut_annee, fin_annee))
        if debut_annee <= debut_segment < fin_annee:
            annee_courante = rang
    if annee_courante is None:
        return ZERO

    _, debut_annee, fin_annee = periodes[annee_courante - 1]
    jours_annee = (fin_annee - debut_annee).days
    jours_restants = (fin_annee - debut_segment).days
    if jours_annee <= 0 or jours_restants <= 0:
        return ZERO

    poids_courant = Decimal(nombre_annees - annee_courante + 1)
    poids_courant_restant = (
        poids_courant * Decimal(jours_restants) / Decimal(jours_annee)
    )
    denominateur = poids_courant_restant + sum(
        (Decimal(nombre_annees - rang + 1)
         for rang in range(annee_courante + 1, nombre_annees + 1)),
        ZERO,
    )
    if denominateur <= ZERO:
        return ZERO

    cumul = ZERO
    for rang, debut_annee, fin_annee in periodes[annee_courante - 1:]:
        debut_periode = max(debut_segment, debut_annee)
        fin_periode = min(limite, fin_annee)
        if fin_periode <= debut_periode:
            continue
        jours_ecoules = (fin_periode - debut_periode).days
        if rang == annee_courante:
            allocation = base_segment * poids_courant_restant / denominateur
            fraction = Decimal(jours_ecoules) / Decimal(jours_restants)
        else:
            poids = Decimal(nombre_annees - rang + 1)
            allocation = base_segment * poids / denominateur
            fraction = Decimal(jours_ecoules) / Decimal((fin_annee - debut_annee).days)
        cumul += allocation * fraction
    return _arrondir_fcfa(cumul)


def _cumul_initial_sans_depreciation(immobilisation, date_exclusive):
    """Cumul du plan initial, sans tenir compte des dépréciations ni reprises."""
    debut = immobilisation.date_mise_en_service
    fin = date_fin_amortissement(immobilisation)
    base = immobilisation.valeur_origine - immobilisation.valeur_residuelle
    if immobilisation.mode_amortissement == immobilisation.UNITE_OEUVRE:
        total = immobilisation.unites_oeuvre_prevues or ZERO
        if total <= ZERO:
            return ZERO
        consommees = sum(
            (d.unites_oeuvre_consommees or ZERO
             for d in immobilisation.dotations.filter(date_fin__lt=date_exclusive)),
            ZERO,
        )
        return _arrondir_fcfa(base * min(consommees, total) / total)
    if immobilisation.mode_amortissement == immobilisation.SOFTY:
        return _cumul_softy_segment(immobilisation, base, debut, date_exclusive)
    jours_total = (fin - debut).days
    if jours_total <= 0:
        raise ValidationError("La période d'amortissement doit contenir au moins un jour.")
    jours = max(0, min((date_exclusive - debut).days, jours_total))
    return _arrondir_fcfa(base * Decimal(jours) / Decimal(jours_total))


def _cumul_theorique(immobilisation, date_exclusive):
    """Cumul du mode choisi, recalculé après chaque dépréciation ou reprise.

    Une évaluation est enregistrée après les dotations de sa date : le nouveau
    plan prend effet le lendemain. Le linéaire répartit la VNC amortissable sur
    les jours restants ; SOFTY conserve les poids décroissants des années
    restant à courir, renormalisés sur la nouvelle base. Les dotations passées
    restent figées et une reprise ne dépasse jamais le plan initial.
    """
    if immobilisation.mode_amortissement == immobilisation.UNITE_OEUVRE:
        return sum(
            (d.montant for d in immobilisation.dotations.filter(date_fin__lt=date_exclusive)),
            ZERO,
        )
    debut = immobilisation.date_mise_en_service
    fin = date_fin_amortissement(immobilisation)
    jours_total = (fin - debut).days
    if jours_total <= 0:
        raise ValidationError("La période d'amortissement doit contenir au moins un jour.")

    limite = min(max(date_exclusive, debut), fin)
    base = immobilisation.valeur_origine - immobilisation.valeur_residuelle
    cumul = ZERO
    debut_segment = debut

    def cumul_segment(base_segment, debut_segment, limite_segment):
        if immobilisation.mode_amortissement == immobilisation.SOFTY:
            return _cumul_softy_segment(
                immobilisation, base_segment, debut_segment, limite_segment,
            )
        jours_restants = (fin - debut_segment).days
        if jours_restants <= 0:
            return ZERO
        jours_ecoules = max(0, min((min(limite_segment, fin) - debut_segment).days, jours_restants))
        if jours_ecoules <= 0 or base_segment <= ZERO:
            return ZERO
        return _arrondir_fcfa(
            base_segment * Decimal(jours_ecoules) / Decimal(jours_restants)
        )

    # Une immobilisation non encore persistée n'a pas d'historique d'ajustements.
    if immobilisation.pk:
        ajustements = immobilisation.ajustements_depreciation.order_by(
            "date_evaluation", "pk"
        ).values_list("date_evaluation", "solde_apres")
    else:
        ajustements = ()

    for date_evaluation, solde_apres in ajustements:
        debut_nouveau_plan = min(fin, max(debut_segment, date_evaluation + timedelta(days=1)))
        # Si la date demandée précède cet ajustement, conserver l'ancien plan.
        if limite <= debut_nouveau_plan:
            return cumul + cumul_segment(base, debut_segment, limite)

        cumul += cumul_segment(base, debut_segment, debut_nouveau_plan)
        # Les dotations cumulées jusqu'à l'évaluation sont figées. Le solde
        # 29 restant diminue la VNC qui sera amortie sur la durée restante.
        vnc_apres_ajustement = max(
            ZERO, immobilisation.valeur_origine - cumul - solde_apres
        )
        base = max(ZERO, vnc_apres_ajustement - immobilisation.valeur_residuelle)
        debut_segment = debut_nouveau_plan

    return cumul + cumul_segment(base, debut_segment, limite)


def _calculer_dotation_unites_oeuvre(immobilisation, date_debut, unites_oeuvre_consommees):
    """Répartit la base sur les unités réellement consommées, sans prorata temporis."""
    try:
        consommees = Decimal(str(unites_oeuvre_consommees))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Indiquez un nombre valide d'unités d'œuvre consommées.")
    if consommees <= ZERO:
        raise ValidationError("Les unités d'œuvre consommées doivent être strictement positives.")
    if consommees != consommees.quantize(Decimal("0.001")):
        raise ValidationError("Les unités d'œuvre sont saisies avec au maximum trois décimales.")

    total = immobilisation.unites_oeuvre_prevues or ZERO
    if total <= ZERO:
        raise ValidationError("Configurez le total d'unités d'œuvre prévues.")
    if immobilisation.pk:
        dotations = list(
            immobilisation.dotations.filter(date_fin__lt=date_debut).order_by("date_fin", "pk")
        )
        ajustements = list(
            immobilisation.ajustements_depreciation.filter(date_evaluation__lt=date_debut)
            .order_by("date_evaluation", "pk")
        )
    else:
        dotations, ajustements = [], []

    unites_avant = sum((d.unites_oeuvre_consommees or ZERO for d in dotations), ZERO)
    amortissements_avant = sum((d.montant for d in dotations), ZERO)
    if unites_avant + consommees > total:
        raise ValidationError("Les unités consommées dépassent le total prévu.")

    derniere_evaluation = ajustements[-1] if ajustements else None
    if derniere_evaluation:
        dotations_reference = [
            d for d in dotations if d.date_fin <= derniere_evaluation.date_evaluation
        ]
        unites_reference = sum(
            (d.unites_oeuvre_consommees or ZERO for d in dotations_reference), ZERO,
        )
        amortissements_reference = sum((d.montant for d in dotations_reference), ZERO)
        solde_depreciation = derniere_evaluation.solde_apres
    else:
        unites_reference = ZERO
        amortissements_reference = ZERO
        solde_depreciation = ZERO

    unites_restantes_reference = total - unites_reference
    if unites_restantes_reference <= ZERO:
        raise ValidationError("Toutes les unités d'œuvre prévues ont déjà été consommées.")
    unites_deja_depuis_reference = unites_avant - unites_reference
    if unites_deja_depuis_reference + consommees > unites_restantes_reference:
        raise ValidationError("Les unités consommées dépassent le total restant après le dernier ajustement.")

    base_reference = max(
        ZERO,
        immobilisation.valeur_origine - amortissements_reference
        - solde_depreciation - immobilisation.valeur_residuelle,
    )
    amortissements_depuis_reference = amortissements_avant - amortissements_reference
    restant_a_amortir = max(ZERO, base_reference - amortissements_depuis_reference)
    if unites_deja_depuis_reference + consommees == unites_restantes_reference:
        montant = restant_a_amortir
    else:
        montant = _arrondir_fcfa(base_reference * consommees / unites_restantes_reference)
        montant = min(montant, restant_a_amortir)
    return max(ZERO, montant)


def calculer_dotation(
    immobilisation, date_debut, date_fin, unites_oeuvre_consommees=None,
):
    """Calcule la dotation du mode retenu, sans créer d'écriture comptable."""
    if immobilisation.reprise_sage_a_rapprocher:
        raise ValidationError(
            "Rapprochez les soldes d'ouverture 2/28/29 et les dotations Sage avant tout calcul d'amortissement."
        )
    if not date_debut or not date_fin or date_fin < date_debut:
        raise ValidationError("Indiquez une période valide.")
    if not immobilisation.date_mise_en_service or not immobilisation.duree_mois:
        raise ValidationError("Configurez d'abord la mise en service et la durée.")
    fin_exclusive = date_fin_amortissement(immobilisation)
    if date_debut < immobilisation.date_mise_en_service:
        raise ValidationError("La période précède la mise en service.")
    if date_fin >= fin_exclusive:
        raise ValidationError("La période dépasse la fin d'amortissement.")
    if immobilisation.mode_amortissement == immobilisation.UNITE_OEUVRE:
        if unites_oeuvre_consommees is None:
            raise ValidationError("Indiquez les unités d'œuvre consommées pour cette période.")
        return _calculer_dotation_unites_oeuvre(
            immobilisation, date_debut, unites_oeuvre_consommees,
        )
    if unites_oeuvre_consommees is not None:
        raise ValidationError("Ne renseignez des unités consommées que pour la méthode par unités d'œuvre.")
    cumul_avant = _cumul_theorique(immobilisation, date_debut)
    cumul_apres = _cumul_theorique(immobilisation, date_fin + timedelta(days=1))
    return max(ZERO, cumul_apres - cumul_avant)


@transaction.atomic
def enregistrer_acquisition(ligne, date_acquisition, montant, compte, ecriture, utilisateur=None):
    """Crée la fiche liée à la ligne d'achat immobilisée dans la transaction d'acquisition."""
    existante = Immobilisation.objects.filter(ligne_achat=ligne).first()
    if existante:
        if existante.valeur_origine != montant or existante.ecriture_acquisition_id != ecriture.pk:
            raise ValidationError("La fiche d'immobilisation liée à cet achat ne correspond plus à l'acquisition.")
        return existante
    fiche = Immobilisation(
        ligne_achat=ligne, designation=ligne.libelle()[:150],
        date_acquisition=date_acquisition, valeur_origine=montant,
        compte_immobilisation=compte, ecriture_acquisition=ecriture, cree_par=utilisateur,
    )
    fiche.full_clean()
    fiche.save()
    return fiche


@transaction.atomic
def comptabiliser_dotation(
    immobilisation, date_debut, date_fin, utilisateur=None, unites_oeuvre_consommees=None,
):
    """Passe une dotation unique, consécutive et équilibrée dans le journal OD choisi."""
    from apps.comptabilite.models import Journal
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(immobilisation, "pk", immobilisation)
    fiche = Immobilisation.objects.select_for_update().select_related(
        "compte_immobilisation", "compte_amortissement", "compte_dotation", "journal", "vehicule",
    ).get(pk=pk)
    fiche.full_clean()
    if fiche.reprise_sage_a_rapprocher:
        raise ValidationError(
            "Rapprochez les soldes d'ouverture 2/28/29 et les dotations Sage avant toute dotation."
        )
    sortie_en_cours = SortieImmobilisation.objects.filter(immobilisation=fiche).first()
    if sortie_en_cours:
        if sortie_en_cours.ecriture_sortie_id:
            raise ValidationError("Une immobilisation sortie ne peut plus recevoir de dotation.")
        if date_fin >= sortie_en_cours.date_sortie:
            raise ValidationError(
                f"La dotation doit s'arrêter avant la sortie prévue du {sortie_en_cours.date_sortie:%d/%m/%Y}."
            )
    if not fiche.date_mise_en_service or not fiche.duree_mois:
        raise ValidationError("Configurez d'abord la mise en service et la durée.")
    if fiche.compte_amortissement_id is None or fiche.compte_dotation_id is None or fiche.journal_id is None:
        raise ValidationError("Renseignez les comptes 28 et 68 et le journal OD.")
    if fiche.journal.type_journal != Journal.TYPE_OD:
        raise ValidationError("Le journal choisi n'est pas un journal d'opérations diverses.")
    derniere = fiche.dotations.order_by("-date_fin", "-pk").first()
    attendu = derniere.date_fin + timedelta(days=1) if derniere else fiche.date_mise_en_service
    if date_debut != attendu:
        raise ValidationError(f"La prochaine période doit commencer le {attendu:%d/%m/%Y}.")
    if fiche.dotations.filter(date_debut__lte=date_fin, date_fin__gte=date_debut).exists():
        raise ValidationError("Une dotation existe déjà sur cette période.")
    montant = calculer_dotation(
        fiche, date_debut, date_fin, unites_oeuvre_consommees=unites_oeuvre_consommees,
    )
    if montant <= ZERO:
        raise ValidationError("La dotation calculée est nulle ; aucune écriture n'a été créée.")
    ligne_charge = {"compte": fiche.compte_dotation, "debit": montant}
    if fiche.vehicule_id:
        ligne_charge.update(vehicule=fiche.vehicule, section=fiche.vehicule.section)
    ecriture = creer_ecriture(
        fiche.journal, date_fin,
        f"Dotation amortissement {fiche.numero} — {fiche.designation}",
        [ligne_charge, {"compte": fiche.compte_amortissement, "credit": montant}],
        reference=f"{fiche.numero}-{date_fin:%Y%m%d}",
        origine=f"AM:{fiche.uid.hex}:{date_debut:%y%m%d}:{date_fin:%y%m%d}",
    )
    dotation = DotationAmortissement(
        immobilisation=fiche, date_debut=date_debut, date_fin=date_fin,
        montant=montant, unites_oeuvre_consommees=unites_oeuvre_consommees,
        ecriture=ecriture, cree_par=utilisateur,
    )
    dotation.full_clean()
    dotation.save()
    _comptabiliser_reprise_plus_value_dotation(dotation, utilisateur)
    return dotation



class SortieImmobilisation(models.Model):
    """Sortie auditée d'un bien : vente (HAO/courante) ou mise au rebut."""

    CESSION, REBUT, REBUT_ASSURE = "CESSION", "REBUT", "REBUT_ASSURE"
    TYPES = [
        (CESSION, "Cession / vente"),
        (REBUT, "Mise au rebut / destruction sans indemnité"),
        (REBUT_ASSURE, "Destruction assurée — indemnité distincte"),
    ]
    HAO, COURANTE = "HAO", "COURANTE"
    MODES = [
        (HAO, "Opération HAO — comptes 81/82"),
        (COURANTE, "Cession courante — comptes 654/754"),
    ]

    immobilisation = models.OneToOneField(
        Immobilisation, on_delete=models.PROTECT, related_name="sortie",
    )
    type_sortie = models.CharField(max_length=12, choices=TYPES)
    mode_comptable = models.CharField(max_length=10, choices=MODES)
    date_facture = models.DateField(null=True, blank=True)
    date_sortie = models.DateField()
    reference_document = models.CharField(max_length=50, blank=True)
    motif = models.CharField(max_length=200, blank=True)
    prix_cession = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    montant_tva = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    amortissements_cumules = models.DecimalField(max_digits=14, decimal_places=0)
    valeur_nette_comptable = models.DecimalField(max_digits=14, decimal_places=0)
    compte_valeur_sortie = models.ForeignKey(
        "comptabilite.Compte", on_delete=models.PROTECT, related_name="+",
    )
    compte_produit_cession = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    compte_contrepartie = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    compte_tva = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    tiers = models.ForeignKey(
        "commercial.Tiers", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    journal_vente = models.ForeignKey(
        "comptabilite.Journal", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    journal_sortie = models.ForeignKey(
        "comptabilite.Journal", on_delete=models.PROTECT, related_name="+",
    )
    ecriture_vente = models.OneToOneField(
        "comptabilite.Ecriture", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    ecriture_sortie = models.OneToOneField(
        "comptabilite.Ecriture", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    # Une indemnité de destruction peut être reconnue après la sortie du bien.
    date_indemnisation = models.DateField(null=True, blank=True)
    reference_indemnisation = models.CharField(max_length=50, blank=True, default="")
    montant_indemnite = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    compte_produit_indemnite = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    compte_contrepartie_indemnite = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    tiers_assureur = models.ForeignKey(
        "commercial.Tiers", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    journal_indemnite = models.ForeignKey(
        "comptabilite.Journal", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    ecriture_indemnite = models.OneToOneField(
        "comptabilite.Ecriture", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date_sortie", "pk"]
        verbose_name = "Sortie d'immobilisation"
        verbose_name_plural = "Sorties d'immobilisations"

    def __str__(self):
        return f"{self.immobilisation.numero} — {self.get_type_sortie_display()} du {self.date_sortie:%d/%m/%Y}"

    def clean(self):
        erreurs = {}
        if self.immobilisation_id and self.date_sortie < self.immobilisation.date_acquisition:
            erreurs["date_sortie"] = "La sortie ne peut précéder l'acquisition."
        if self.prix_cession < ZERO or self.montant_tva < ZERO:
            erreurs["prix_cession"] = "Le prix et la TVA ne peuvent pas être négatifs."
        if self.amortissements_cumules < ZERO or self.valeur_nette_comptable < ZERO:
            erreurs["valeur_nette_comptable"] = "Les valeurs de sortie ne peuvent pas être négatives."
        if self.journal_sortie_id and self.journal_sortie.type_journal != "OD":
            erreurs["journal_sortie"] = "La sortie du patrimoine doit être passée dans un journal OD."
        if self.type_sortie == self.CESSION:
            if any((
                self.date_indemnisation, (self.reference_indemnisation or "").strip(),
                self.montant_indemnite, self.compte_produit_indemnite_id,
                self.compte_contrepartie_indemnite_id, self.tiers_assureur_id,
                self.journal_indemnite_id, self.ecriture_indemnite_id,
            )):
                erreurs["type_sortie"] = "Une cession ne peut porter une indemnité de destruction."
            if not self.date_facture:
                erreurs["date_facture"] = "Indiquez la date de la facture de cession."
            elif self.date_facture < self.immobilisation.date_acquisition:
                erreurs["date_facture"] = "La facture de cession ne peut précéder l'acquisition."
            elif self.date_facture > self.date_sortie:
                erreurs["date_facture"] = "La facture ne peut être postérieure à la sortie prévue du patrimoine."
            prefixe_valeur, prefixe_produit = (
                ("81", "82") if self.mode_comptable == self.HAO else ("654", "754")
            )
            if self.mode_comptable not in (self.HAO, self.COURANTE):
                erreurs["mode_comptable"] = "Choisissez le traitement HAO ou cession courante."
            if self.prix_cession <= ZERO:
                erreurs["prix_cession"] = "Le prix de cession hors taxes doit être positif."
            if not self.reference_document.strip():
                erreurs["reference_document"] = "Indiquez la référence de la facture ou de l'acte de cession."
            if not self.compte_valeur_sortie_id or not self.compte_valeur_sortie.actif or not self.compte_valeur_sortie.numero.startswith(prefixe_valeur):
                erreurs["compte_valeur_sortie"] = f"Choisissez un compte actif commençant par {prefixe_valeur}."
            if not self.compte_produit_cession_id or not self.compte_produit_cession.actif or not self.compte_produit_cession.numero.startswith(prefixe_produit):
                erreurs["compte_produit_cession"] = f"Choisissez un compte actif commençant par {prefixe_produit}."
            prefixe_creance = "485" if self.mode_comptable == self.HAO else "414"
            if not self.compte_contrepartie_id or not self.compte_contrepartie.actif:
                erreurs["compte_contrepartie"] = "Choisissez un compte de créance actif (485 en HAO, 414 en courant) ou une trésorerie classe 5."
            elif self.compte_contrepartie.numero.startswith(prefixe_creance):
                if not self.tiers_id:
                    erreurs["tiers"] = "Rattachez la créance de cession à l'acquéreur."
                elif self.tiers.type_tiers != "CLIENT" or not self.tiers.actif:
                    erreurs["tiers"] = "L'acquéreur doit être un tiers client actif."
            elif self.compte_contrepartie.classe == 5:
                if self.tiers_id:
                    erreurs["tiers"] = "Une contrepartie de trésorerie ne doit pas être rattachée à un tiers."
            else:
                erreurs["compte_contrepartie"] = f"La contrepartie doit être le compte {prefixe_creance} ou un compte de trésorerie classe 5."
            if not self.journal_vente_id or self.journal_vente.type_journal != "VENTE":
                erreurs["journal_vente"] = "Choisissez un journal de ventes pour la facture de cession."
            if self.montant_tva > ZERO:
                if not self.compte_tva_id or not self.compte_tva.actif or not self.compte_tva.numero.startswith("443"):
                    erreurs["compte_tva"] = "Choisissez un compte actif de TVA collectée commençant par 443."
            elif self.compte_tva_id:
                erreurs["compte_tva"] = "Ne renseignez un compte de TVA que si un montant de TVA est saisi."
        elif self.type_sortie in (self.REBUT, self.REBUT_ASSURE):
            if self.date_facture:
                erreurs["date_facture"] = "Une destruction ne comporte pas de facture de cession."
            prefixe_rebut = "81" if self.mode_comptable == self.HAO else "654"
            if self.mode_comptable not in (self.HAO, self.COURANTE):
                erreurs["mode_comptable"] = "Choisissez le traitement HAO ou courant."
            if self.prix_cession or self.montant_tva:
                erreurs["prix_cession"] = "Une destruction ne comporte ni prix de vente ni TVA."
            if not self.motif.strip():
                erreurs["motif"] = "Indiquez le motif ou le numéro du procès-verbal de destruction."
            if not self.compte_valeur_sortie_id or not self.compte_valeur_sortie.actif or not self.compte_valeur_sortie.numero.startswith(prefixe_rebut):
                erreurs["compte_valeur_sortie"] = f"Une destruction utilise un compte {prefixe_rebut} actif."
            if any((
                self.compte_produit_cession_id, self.compte_contrepartie_id, self.compte_tva_id,
                self.tiers_id, self.journal_vente_id, self.ecriture_vente_id,
            )):
                erreurs["type_sortie"] = "Une destruction ne doit pas contenir de facture de vente."

            champs_indemnite = (
                self.date_indemnisation, (self.reference_indemnisation or "").strip(),
                self.montant_indemnite, self.compte_produit_indemnite_id,
                self.compte_contrepartie_indemnite_id, self.tiers_assureur_id,
                self.journal_indemnite_id, self.ecriture_indemnite_id,
            )
            if self.type_sortie == self.REBUT:
                if any(champs_indemnite):
                    erreurs["type_sortie"] = "Une mise au rebut non assurée ne peut porter une indemnité."
            else:
                if not self.reference_document.strip():
                    erreurs["reference_document"] = "Indiquez le procès-verbal ou la référence du dossier de sinistre."
                if self.ecriture_indemnite_id:
                    prefixe_produit = "82" if self.mode_comptable == self.HAO else "754"
                    prefixe_creance = "485" if self.mode_comptable == self.HAO else "414"
                    if not self.date_indemnisation:
                        erreurs["date_indemnisation"] = "Indiquez la date de reconnaissance de l'indemnité."
                    elif self.date_indemnisation < self.date_sortie:
                        erreurs["date_indemnisation"] = "L'indemnité ne peut être reconnue avant la date de destruction."
                    if self.montant_indemnite <= ZERO:
                        erreurs["montant_indemnite"] = "Le montant de l'indemnité doit être positif."
                    if not (self.reference_indemnisation or "").strip():
                        erreurs["reference_indemnisation"] = "Indiquez la référence de l'accord ou du dossier assureur."
                    if not self.compte_produit_indemnite_id or not self.compte_produit_indemnite.actif or not self.compte_produit_indemnite.numero.startswith(prefixe_produit):
                        erreurs["compte_produit_indemnite"] = f"Choisissez un compte actif commençant par {prefixe_produit}."
                    if not self.compte_contrepartie_indemnite_id or not self.compte_contrepartie_indemnite.actif:
                        erreurs["compte_contrepartie_indemnite"] = f"Choisissez le compte {prefixe_creance} ou une trésorerie classe 5."
                    elif self.compte_contrepartie_indemnite.numero.startswith(prefixe_creance):
                        if not self.tiers_assureur_id:
                            erreurs["tiers_assureur"] = "Rattachez la créance à l'assureur."
                        elif self.tiers_assureur.type_tiers != "FOURNISSEUR" or not self.tiers_assureur.actif:
                            erreurs["tiers_assureur"] = "L'assureur doit être un tiers fournisseur actif."
                    elif self.compte_contrepartie_indemnite.classe == 5:
                        if self.tiers_assureur_id:
                            erreurs["tiers_assureur"] = "Une indemnité encaissée directement ne doit pas être rattachée à un tiers."
                    else:
                        erreurs["compte_contrepartie_indemnite"] = f"La contrepartie doit être le compte {prefixe_creance} ou une trésorerie classe 5."
                    if not self.journal_indemnite_id or self.journal_indemnite.type_journal != "OD":
                        erreurs["journal_indemnite"] = "Choisissez un journal OD pour l'indemnité."
                elif any(champs_indemnite):
                    erreurs["indemnite_assurance"] = "Les paramètres d'indemnité doivent être enregistrés avec leur écriture comptable."
        else:
            erreurs["type_sortie"] = "Type de sortie inconnu."
        if erreurs:
            raise ValidationError(erreurs)

    @property
    def resultat_cession(self):
        if self.type_sortie != self.CESSION:
            return ZERO
        return self.prix_cession - self.valeur_nette_comptable


class EchangeImmobilisation(models.Model):
    """Échange audité : cession de l'ancien bien, acquisition du nouveau et compensation TTC."""

    ancienne_sortie = models.OneToOneField(
        "garage.SortieImmobilisation", on_delete=models.PROTECT, related_name="echange",
    )
    immobilisation_nouvelle = models.OneToOneField(
        "garage.Immobilisation", on_delete=models.PROTECT, related_name="echange_entree",
    )
    fournisseur = models.ForeignKey("commercial.Tiers", on_delete=models.PROTECT, related_name="+")
    compte_481 = models.ForeignKey("comptabilite.Compte", on_delete=models.PROTECT, related_name="+")
    compte_tva_achat = models.ForeignKey(
        "comptabilite.Compte", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    montant_tva_achat = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    journal_achat = models.ForeignKey("comptabilite.Journal", on_delete=models.PROTECT, related_name="+")
    journal_reglement = models.ForeignKey("comptabilite.Journal", on_delete=models.PROTECT, related_name="+")
    date_reglement = models.DateField()
    reference_facture_nouvelle = models.CharField(max_length=50)
    reference_reglement = models.CharField(max_length=50)
    soulte_ttc = models.DecimalField(
        "Soulte TTC (+ à payer, - à recevoir)", max_digits=14, decimal_places=0,
    )
    ecriture_acquisition = models.OneToOneField(
        "comptabilite.Ecriture", on_delete=models.PROTECT, related_name="+",
    )
    ecriture_reglement = models.OneToOneField(
        "comptabilite.Ecriture", on_delete=models.PROTECT, related_name="+",
    )
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date_reglement", "pk"]
        verbose_name = "Échange d'immobilisations"
        verbose_name_plural = "Échanges d'immobilisations"

    def __str__(self):
        return f"{self.ancienne_sortie.immobilisation.numero} → {self.immobilisation_nouvelle.numero}"

    def clean(self):
        erreurs = {}
        if self.ancienne_sortie_id:
            sortie = self.ancienne_sortie
            if sortie.type_sortie != SortieImmobilisation.CESSION or not sortie.ecriture_vente_id:
                erreurs["ancienne_sortie"] = "L'ancien bien doit être vendu et sa facture comptabilisée."
            if (not sortie.compte_contrepartie_id
                    or not sortie.compte_contrepartie.numero.startswith(("485", "414"))):
                erreurs["ancienne_sortie"] = "La reprise doit être portée par une créance 485 ou 414."
            if not sortie.tiers_id or sortie.tiers.type_tiers != "CLIENT" or not sortie.tiers.actif:
                erreurs["ancienne_sortie"] = "L'acquéreur de l'ancien bien doit être un client actif."
        if self.immobilisation_nouvelle_id and self.ancienne_sortie_id:
            if self.immobilisation_nouvelle_id == self.ancienne_sortie.immobilisation_id:
                erreurs["immobilisation_nouvelle"] = "L'ancien bien ne peut pas être repris comme nouveau bien."
        if self.fournisseur_id and (
            self.fournisseur.type_tiers != "FOURNISSEUR" or not self.fournisseur.actif
        ):
            erreurs["fournisseur"] = "Le fournisseur du nouveau bien doit être actif."
        if self.compte_481_id and (
            not self.compte_481.actif or not self.compte_481.numero.startswith("481")
        ):
            erreurs["compte_481"] = "La dette d'investissement doit utiliser un compte 481 actif."
        if self.montant_tva_achat < ZERO:
            erreurs["montant_tva_achat"] = "La TVA d'achat ne peut pas être négative."
        if self.montant_tva_achat > ZERO and (
            not self.compte_tva_achat_id or not self.compte_tva_achat.actif
            or not self.compte_tva_achat.numero.startswith("445")
        ):
            erreurs["compte_tva_achat"] = "La TVA récupérable sur le nouveau bien doit utiliser un compte 445 actif."
        if self.journal_achat_id and self.journal_achat.type_journal != "ACHAT":
            erreurs["journal_achat"] = "L'acquisition du nouveau bien doit être passée dans un journal d'achats."
        if self.journal_reglement_id:
            if self.soulte_ttc != ZERO and self.journal_reglement.type_journal != "TRESORERIE":
                erreurs["journal_reglement"] = "Une soulte non nulle doit être réglée dans un journal de trésorerie."
            elif self.soulte_ttc == ZERO and self.journal_reglement.type_journal != "OD":
                erreurs["journal_reglement"] = "Une compensation sans soulte doit être passée dans un journal OD."
            if self.soulte_ttc != ZERO:
                tresorerie = self.journal_reglement.compte_tresorerie
                if not tresorerie or not tresorerie.actif or tresorerie.classe != 5:
                    erreurs["journal_reglement"] = "Le journal de règlement doit être rattaché à un compte de trésorerie actif."
        if self.ancienne_sortie_id and self.immobilisation_nouvelle_id:
            sortie = self.ancienne_sortie
            nouvelle = self.immobilisation_nouvelle
            if sortie.date_facture and self.date_reglement < sortie.date_facture:
                erreurs["date_reglement"] = "Le règlement ne peut précéder la facture de reprise."
            if self.date_reglement < nouvelle.date_acquisition:
                erreurs["date_reglement"] = "Le règlement ne peut précéder l'acquisition du nouveau bien."
            soulte_attendue = (
                nouvelle.valeur_origine + self.montant_tva_achat
                - sortie.prix_cession - sortie.montant_tva
            )
            if self.soulte_ttc != soulte_attendue:
                erreurs["soulte_ttc"] = "La soulte doit égaler le total TTC du nouveau bien moins le total TTC de la reprise."
            if self.ecriture_acquisition_id and nouvelle.ecriture_acquisition_id != self.ecriture_acquisition_id:
                erreurs["ecriture_acquisition"] = "L'écriture d'acquisition doit être liée à la nouvelle immobilisation."
        if not (self.reference_facture_nouvelle or "").strip():
            erreurs["reference_facture_nouvelle"] = "Indiquez la facture du nouveau bien."
        if not (self.reference_reglement or "").strip():
            erreurs["reference_reglement"] = "Indiquez la référence de compensation ou de règlement."
        if self.ecriture_acquisition_id and not self.ecriture_acquisition.equilibree:
            erreurs["ecriture_acquisition"] = "L'écriture d'acquisition doit être équilibrée."
        if self.ecriture_reglement_id and not self.ecriture_reglement.equilibree:
            erreurs["ecriture_reglement"] = "L'écriture de règlement doit être équilibrée."
        if erreurs:
            raise ValidationError(erreurs)


@transaction.atomic
def enregistrer_cession(
    immobilisation, date_facture, date_sortie, journal_sortie, compte_valeur_sortie,
    utilisateur=None, mode_comptable=None, prix_cession=ZERO, montant_tva=ZERO,
    compte_produit_cession=None, compte_contrepartie=None, compte_tva=None,
    tiers=None, journal_vente=None, reference_document="", motif="",
):
    """Enregistre la facture à sa date sans sortir immédiatement le bien du bilan.

    La sortie OD est différée à date_sortie. Les dotations restent possibles
    jusqu'à la veille de cette date, puis comptabiliser_decomptabilisation()
    solde le patrimoine dans le journal OD.
    """
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(immobilisation, "pk", immobilisation)
    fiche = Immobilisation.objects.select_for_update().select_related(
        "compte_immobilisation", "compte_amortissement", "vehicule",
    ).get(pk=pk)
    if fiche.reprise_sage_a_rapprocher:
        raise ValidationError(
            "Rapprochez les soldes d'ouverture 2/28/29 et les dotations Sage avant toute sortie du patrimoine."
        )
    if SortieImmobilisation.objects.filter(immobilisation=fiche).exists():
        raise ValidationError("Une cession ou sortie est déjà enregistrée pour cette immobilisation.")
    affectation_remploi = AffectationPlusValueReinvestissement.objects.select_for_update().filter(
        immobilisation_nouvelle=fiche,
    ).first()
    if affectation_remploi and affectation_remploi.solde > ZERO:
        raise ValidationError(
            "Le bien porte encore un solde de plus-value à réinvestir en compte 152. "
            "Régularisez ce suivi avant sa sortie du patrimoine."
        )
    if date_facture < fiche.date_acquisition:
        raise ValidationError("La facture de cession ne peut précéder l'acquisition.")
    if date_sortie < date_facture:
        raise ValidationError("La sortie du patrimoine ne peut précéder la facture.")
    if fiche.date_mise_en_service and date_sortie < fiche.date_mise_en_service:
        raise ValidationError("La sortie ne peut précéder la mise en service.")
    if mode_comptable not in (SortieImmobilisation.HAO, SortieImmobilisation.COURANTE):
        raise ValidationError("Le régime comptable HAO ou courant doit être choisi explicitement.")

    prix_cession = Decimal(str(prix_cession or 0))
    montant_tva = Decimal(str(montant_tva or 0))
    amortissements = fiche.amortissements_cumules
    if amortissements > fiche.valeur_origine:
        raise ValidationError("Le cumul des amortissements dépasse la valeur d'origine.")
    sortie = SortieImmobilisation(
        immobilisation=fiche, type_sortie=SortieImmobilisation.CESSION,
        mode_comptable=mode_comptable, date_facture=date_facture, date_sortie=date_sortie,
        reference_document=(reference_document or "").strip(), motif=(motif or "").strip(),
        prix_cession=prix_cession, montant_tva=montant_tva,
        amortissements_cumules=amortissements,
        valeur_nette_comptable=fiche.valeur_origine - amortissements,
        compte_valeur_sortie=compte_valeur_sortie,
        compte_produit_cession=compte_produit_cession,
        compte_contrepartie=compte_contrepartie, compte_tva=compte_tva,
        tiers=tiers, journal_vente=journal_vente, journal_sortie=journal_sortie,
        cree_par=utilisateur,
    )
    sortie.full_clean(exclude=["ecriture_vente", "ecriture_sortie"])

    axe = {}
    if fiche.vehicule_id:
        axe = {"vehicule": fiche.vehicule, "section": fiche.vehicule.section}
    total_facture = prix_cession + montant_tva
    lignes_vente = [
        {"compte": compte_contrepartie, "debit": total_facture, **({"tiers": tiers} if tiers else {})},
        {"compte": compte_produit_cession, "credit": prix_cession, **axe},
    ]
    if montant_tva:
        lignes_vente.append({"compte": compte_tva, "credit": montant_tva})
    ecriture_vente = creer_ecriture(
        journal_vente, date_facture,
        f"Cession immobilisation {fiche.numero} — {fiche.designation}",
        lignes_vente, reference=reference_document,
        origine=f"SC:{fiche.uid.hex}:{date_facture:%y%m%d}",
    )
    sortie.ecriture_vente = ecriture_vente
    sortie.full_clean()
    sortie.save()
    return sortie


@transaction.atomic
def comptabiliser_decomptabilisation(sortie, utilisateur=None):
    """Passe la pièce OD de sortie à la date prévue, après l'arrêt des dotations."""
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(sortie, "pk", sortie)
    sortie = SortieImmobilisation.objects.select_for_update().select_related(
        "journal_sortie", "compte_valeur_sortie", "ecriture_vente",
    ).get(pk=pk)
    if sortie.type_sortie != SortieImmobilisation.CESSION or not sortie.ecriture_vente_id:
        raise ValidationError("Seule une cession déjà facturée peut être décomptabilisée séparément.")
    if sortie.ecriture_sortie_id:
        raise ValidationError("La sortie du patrimoine est déjà comptabilisée.")

    fiche = Immobilisation.objects.select_for_update().select_related(
        "compte_immobilisation", "compte_amortissement", "vehicule",
    ).get(pk=sortie.immobilisation_id)
    if fiche.reprise_sage_a_rapprocher:
        raise ValidationError(
            "Rapprochez les soldes d'ouverture 2/28/29 avant de décomptabiliser cette immobilisation."
        )
    affectation_remploi = AffectationPlusValueReinvestissement.objects.select_for_update().filter(
        immobilisation_nouvelle_id=sortie.immobilisation_id,
    ).first()
    if affectation_remploi and affectation_remploi.solde > ZERO:
        raise ValidationError(
            "Le bien porte encore un solde de plus-value à réinvestir en compte 152. "
            "Régularisez ce suivi avant sa sortie du patrimoine."
        )
    date_sortie = sortie.date_sortie
    if date_sortie < sortie.date_facture:
        raise ValidationError("La sortie du patrimoine ne peut précéder la facture.")
    if fiche.date_mise_en_service and date_sortie < fiche.date_mise_en_service:
        raise ValidationError("La sortie ne peut précéder la mise en service.")
    if fiche.depreciations_cumulees > ZERO:
        raise ValidationError("Reprenez les dépréciations du compte 29 avant de sortir le bien du patrimoine.")

    if fiche.date_mise_en_service and fiche.duree_mois and date_sortie > fiche.date_mise_en_service:
        fin_exclusive = date_fin_amortissement(fiche)
        date_attendue = min(date_sortie - timedelta(days=1), fin_exclusive - timedelta(days=1))
        derniere = fiche.dotations.order_by("-date_fin", "-pk").first()
        if not derniere or derniere.date_fin != date_attendue:
            raise ValidationError(
                f"Comptabilisez les dotations jusqu'au {date_attendue:%d/%m/%Y} avant la sortie du bien."
            )

    amortissements = fiche.amortissements_cumules
    if amortissements > fiche.valeur_origine:
        raise ValidationError("Le cumul des amortissements dépasse la valeur d'origine.")
    if amortissements and not fiche.compte_amortissement_id:
        raise ValidationError("Le compte 28 est requis pour solder les amortissements cumulés.")
    valeur_nette = fiche.valeur_origine - amortissements

    axe = {}
    if fiche.vehicule_id:
        axe = {"vehicule": fiche.vehicule, "section": fiche.vehicule.section}
    lignes_sortie = []
    if valeur_nette:
        lignes_sortie.append({"compte": sortie.compte_valeur_sortie, "debit": valeur_nette, **axe})
    if amortissements:
        lignes_sortie.append({"compte": fiche.compte_amortissement, "debit": amortissements, **axe})
    lignes_sortie.append({"compte": fiche.compte_immobilisation, "credit": fiche.valeur_origine, **axe})
    ecriture_sortie = creer_ecriture(
        sortie.journal_sortie, date_sortie,
        f"Sortie immobilisation {fiche.numero} — {fiche.designation}",
        lignes_sortie, reference=f"{fiche.numero}-{date_sortie:%Y%m%d}",
        origine=f"SO:{fiche.uid.hex}:{date_sortie:%y%m%d}",
    )
    sortie.amortissements_cumules = amortissements
    sortie.valeur_nette_comptable = valeur_nette
    sortie.ecriture_sortie = ecriture_sortie
    sortie.full_clean()
    sortie.save(update_fields=["amortissements_cumules", "valeur_nette_comptable", "ecriture_sortie"])
    return sortie


@transaction.atomic
def comptabiliser_sortie(
    immobilisation, type_sortie, date_sortie, journal_sortie, compte_valeur_sortie,
    utilisateur=None, mode_comptable=None, prix_cession=ZERO,
    montant_tva=ZERO, compte_produit_cession=None, compte_contrepartie=None,
    compte_tva=None, tiers=None, journal_vente=None, reference_document="", motif="",
    date_facture=None,
):
    """Comptabilise la vente puis la décomptabilisation, ou la mise au rebut, dans une transaction unique.

    Les cessions HAO utilisent 81/82 et la créance 485 ; les cessions courantes
    (notamment récurrentes chez un transporteur) utilisent 654/754 et la créance 414.
    Une vente au comptant passe par un compte de trésorerie classe 5. La TVA est un
    montant explicite saisi depuis la facture : aucun taux fiscal n'est présumé.
    """
    from apps.comptabilite.models import Journal
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(immobilisation, "pk", immobilisation)
    fiche = Immobilisation.objects.select_for_update().select_related(
        "compte_immobilisation", "compte_amortissement", "vehicule",
    ).get(pk=pk)
    if fiche.reprise_sage_a_rapprocher:
        raise ValidationError(
            "Rapprochez les soldes d'ouverture 2/28/29 et les dotations Sage avant toute sortie du patrimoine."
        )
    if SortieImmobilisation.objects.filter(immobilisation=fiche).exists():
        raise ValidationError("Cette immobilisation a déjà été sortie du patrimoine.")
    affectation_remploi = AffectationPlusValueReinvestissement.objects.select_for_update().filter(
        immobilisation_nouvelle=fiche,
    ).first()
    if affectation_remploi and affectation_remploi.solde > ZERO:
        raise ValidationError(
            "Le bien porte encore un solde de plus-value à réinvestir en compte 152. "
            "Régularisez ce suivi avant sa sortie du patrimoine."
        )
    if date_sortie < fiche.date_acquisition:
        raise ValidationError("La date de sortie ne peut précéder l'acquisition.")
    if type_sortie == SortieImmobilisation.CESSION:
        date_facture = date_facture or date_sortie
        if date_facture < fiche.date_acquisition or date_facture > date_sortie:
            raise ValidationError("La date de facture doit être comprise entre l'acquisition et la sortie.")
    else:
        date_facture = None
    if mode_comptable not in (SortieImmobilisation.HAO, SortieImmobilisation.COURANTE):
        raise ValidationError("Le régime comptable HAO ou courant doit être choisi explicitement.")
    if fiche.date_mise_en_service and date_sortie < fiche.date_mise_en_service:
        raise ValidationError("La sortie ne peut précéder la mise en service.")
    if fiche.depreciations_cumulees > ZERO:
        raise ValidationError("Reprenez les dépréciations du compte 29 avant de sortir le bien du patrimoine.")

    # L'amortissement doit être arrêté à la veille de la sortie (ou à la fin
    # de la durée prévue si le bien est déjà totalement amorti).
    if fiche.date_mise_en_service and fiche.duree_mois and date_sortie > fiche.date_mise_en_service:
        fin_exclusive = date_fin_amortissement(fiche)
        date_attendue = min(date_sortie - timedelta(days=1), fin_exclusive - timedelta(days=1))
        derniere = fiche.dotations.order_by("-date_fin", "-pk").first()
        if not derniere or derniere.date_fin != date_attendue:
            raise ValidationError(
                f"Comptabilisez les dotations jusqu'au {date_attendue:%d/%m/%Y} avant la sortie du bien."
            )

    amortissements = fiche.amortissements_cumules
    if amortissements > fiche.valeur_origine:
        raise ValidationError("Le cumul des amortissements dépasse la valeur d'origine.")
    valeur_nette = fiche.valeur_origine - amortissements
    if amortissements and not fiche.compte_amortissement_id:
        raise ValidationError("Le compte 28 est requis pour solder les amortissements cumulés.")

    prix_cession = Decimal(str(prix_cession or 0))
    montant_tva = Decimal(str(montant_tva or 0))
    sortie = SortieImmobilisation(
        immobilisation=fiche, type_sortie=type_sortie, mode_comptable=mode_comptable,
        date_facture=date_facture, date_sortie=date_sortie,
        reference_document=(reference_document or "").strip(),
        motif=(motif or "").strip(), prix_cession=prix_cession, montant_tva=montant_tva,
        amortissements_cumules=amortissements, valeur_nette_comptable=valeur_nette,
        compte_valeur_sortie=compte_valeur_sortie, compte_produit_cession=compte_produit_cession,
        compte_contrepartie=compte_contrepartie, compte_tva=compte_tva, tiers=tiers,
        journal_vente=journal_vente, journal_sortie=journal_sortie, cree_par=utilisateur,
    )
    sortie.full_clean(exclude=["ecriture_vente", "ecriture_sortie"])

    axe = {}
    if fiche.vehicule_id:
        axe = {"vehicule": fiche.vehicule, "section": fiche.vehicule.section}

    ecriture_vente = None
    if type_sortie == SortieImmobilisation.CESSION:
        total_facture = prix_cession + montant_tva
        lignes_vente = [
            {"compte": compte_contrepartie, "debit": total_facture, **({"tiers": tiers} if tiers else {})},
            {"compte": compte_produit_cession, "credit": prix_cession, **axe},
        ]
        if montant_tva:
            lignes_vente.append({"compte": compte_tva, "credit": montant_tva})
        ecriture_vente = creer_ecriture(
            journal_vente, date_facture,
            f"Cession immobilisation {fiche.numero} — {fiche.designation}",
            lignes_vente, reference=reference_document,
            origine=f"SC:{fiche.uid.hex}:{date_facture:%y%m%d}",
        )

    lignes_sortie = []
    if valeur_nette:
        lignes_sortie.append({"compte": compte_valeur_sortie, "debit": valeur_nette, **axe})
    if amortissements:
        lignes_sortie.append({"compte": fiche.compte_amortissement, "debit": amortissements, **axe})
    lignes_sortie.append({"compte": fiche.compte_immobilisation, "credit": fiche.valeur_origine, **axe})
    ecriture_sortie = creer_ecriture(
        journal_sortie, date_sortie,
        f"Sortie immobilisation {fiche.numero} — {fiche.designation}",
        lignes_sortie, reference=f"{fiche.numero}-{date_sortie:%Y%m%d}",
        origine=f"SO:{fiche.uid.hex}:{date_sortie:%y%m%d}",
    )

    sortie.ecriture_vente = ecriture_vente
    sortie.ecriture_sortie = ecriture_sortie
    sortie.full_clean()
    sortie.save()
    return sortie

@transaction.atomic
def comptabiliser_indemnite_assurance(
    sortie, date_indemnisation, montant, compte_produit_indemnite,
    compte_contrepartie_indemnite, journal_indemnite,
    tiers_assureur=None, reference_indemnisation="", utilisateur=None,
):
    """Comptabilise séparément l'indemnité reconnue après destruction du bien.

    Destruction totale : 485/82 en HAO, 414/754 pour une opération courante,
    ou débit direct d'un compte de trésorerie. Aucune TVA n'est générée.
    """
    from apps.comptabilite.models import Journal
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(sortie, "pk", sortie)
    sortie = SortieImmobilisation.objects.select_for_update().select_related(
        "immobilisation__vehicule",
    ).get(pk=pk)
    if sortie.type_sortie != SortieImmobilisation.REBUT_ASSURE:
        raise ValidationError("Une indemnité ne peut être enregistrée que sur une destruction assurée.")
    if not sortie.ecriture_sortie_id:
        raise ValidationError("Comptabilisez d'abord la sortie du patrimoine.")
    if sortie.ecriture_indemnite_id:
        raise ValidationError("L'indemnité de cette destruction est déjà comptabilisée.")
    if date_indemnisation is None:
        raise ValidationError("Indiquez la date de reconnaissance de l'indemnité.")
    if date_indemnisation < sortie.date_sortie:
        raise ValidationError("La date d'indemnisation ne peut précéder la destruction.")

    montant = Decimal(str(montant or 0))
    if montant <= ZERO:
        raise ValidationError("Le montant de l'indemnité doit être positif.")
    if not reference_indemnisation or not reference_indemnisation.strip():
        raise ValidationError("Indiquez la référence de l'accord ou du dossier assureur.")
    if sortie.mode_comptable not in (SortieImmobilisation.HAO, SortieImmobilisation.COURANTE):
        raise ValidationError("Le régime comptable de la destruction est invalide.")

    prefixe_produit = "82" if sortie.mode_comptable == SortieImmobilisation.HAO else "754"
    prefixe_creance = "485" if sortie.mode_comptable == SortieImmobilisation.HAO else "414"
    if not compte_produit_indemnite or not compte_produit_indemnite.actif or not compte_produit_indemnite.numero.startswith(prefixe_produit):
        raise ValidationError(f"Choisissez un compte de produit actif commençant par {prefixe_produit}.")
    if not compte_contrepartie_indemnite or not compte_contrepartie_indemnite.actif:
        raise ValidationError(f"Choisissez le compte {prefixe_creance} ou une trésorerie classe 5.")
    if compte_contrepartie_indemnite.numero.startswith(prefixe_creance):
        if not tiers_assureur or tiers_assureur.type_tiers != "FOURNISSEUR" or not tiers_assureur.actif:
            raise ValidationError("Rattachez la créance au compte fournisseur actif de l'assureur.")
    elif compte_contrepartie_indemnite.classe == 5:
        if tiers_assureur:
            raise ValidationError("Une indemnité encaissée directement ne doit pas être rattachée à un tiers.")
    else:
        raise ValidationError(f"La contrepartie doit être le compte {prefixe_creance} ou une trésorerie classe 5.")
    if not journal_indemnite or journal_indemnite.type_journal != Journal.TYPE_OD:
        raise ValidationError("Choisissez un journal OD pour l'indemnité.")

    fiche = sortie.immobilisation
    axe = {}
    if fiche.vehicule_id:
        axe = {"vehicule": fiche.vehicule, "section": fiche.vehicule.section}
    lignes = [
        {
            "compte": compte_contrepartie_indemnite, "debit": montant,
            **({"tiers": tiers_assureur} if tiers_assureur else {}),
        },
        {"compte": compte_produit_indemnite, "credit": montant, **axe},
    ]
    ecriture = creer_ecriture(
        journal_indemnite, date_indemnisation,
        f"Indemnité assurance destruction {fiche.numero} — {fiche.designation}",
        lignes, reference=reference_indemnisation.strip(),
        origine=f"IA:{fiche.uid.hex}:{date_indemnisation:%y%m%d}",
    )
    sortie.date_indemnisation = date_indemnisation
    sortie.reference_indemnisation = reference_indemnisation.strip()
    sortie.montant_indemnite = montant
    sortie.compte_produit_indemnite = compte_produit_indemnite
    sortie.compte_contrepartie_indemnite = compte_contrepartie_indemnite
    sortie.tiers_assureur = tiers_assureur
    sortie.journal_indemnite = journal_indemnite
    sortie.ecriture_indemnite = ecriture
    sortie.full_clean()
    sortie.save(update_fields=[
        "date_indemnisation", "reference_indemnisation", "montant_indemnite",
        "compte_produit_indemnite", "compte_contrepartie_indemnite",
        "tiers_assureur", "journal_indemnite", "ecriture_indemnite",
    ])
    return sortie


@transaction.atomic
def comptabiliser_echange_immobilisation(
    immobilisation_ancienne, date_facture, date_sortie, mode_comptable,
    prix_reprise_ht, montant_tva_reprise, compte_valeur_sortie,
    compte_produit_cession, compte_contrepartie, compte_tva_cession,
    tiers_acquereur, journal_vente, journal_sortie, reference_reprise,
    designation_nouvelle, valeur_nouvelle, compte_immobilisation_nouvelle,
    fournisseur, compte_481, journal_achat, reference_facture_nouvelle,
    date_reglement, journal_reglement, reference_reglement,
    montant_tva_achat=ZERO, compte_tva_achat=None,
    date_mise_en_service=None, valeur_residuelle=ZERO, duree_mois=None,
    mode_amortissement=Immobilisation.LINEAIRE, unite_oeuvre_libelle="",
    unites_oeuvre_prevues=None, compte_amortissement=None, compte_dotation=None,
    journal_amortissement=None, vehicule=None, reference_serie="", emplacement="",
    motif="", utilisateur=None,
):
    """Comptabilise l'échange SYSCOHADA en trois pièces liées et une seule transaction.

    Ancien bien : cession 81/82 ou 654/754, puis sortie OD (immédiate ou différée).
    Nouveau bien : débit classe 2 et TVA récupérable explicite, crédit 481.
    Compensation : débit 481, crédit 485/414 et soulte en trésorerie si elle existe.
    Aucun taux de TVA n'est supposé ; la soulte est calculée sur les totaux TTC saisis.
    """
    from apps.commercial.models import Tiers
    from apps.comptabilite.models import Journal
    from apps.comptabilite.services import creer_ecriture

    ancienne = Immobilisation.objects.select_for_update().select_related(
        "compte_immobilisation", "compte_amortissement", "vehicule",
    ).get(pk=getattr(immobilisation_ancienne, "pk", immobilisation_ancienne))
    if ancienne.reprise_sage_a_rapprocher:
        raise ValidationError(
            "Rapprochez les soldes d'ouverture 2/28/29 avant tout échange de cette immobilisation."
        )
    if SortieImmobilisation.objects.filter(immobilisation=ancienne).exists():
        raise ValidationError("L'ancien bien a déjà une cession ou une sortie enregistrée.")
    if date_sortie < date_facture:
        raise ValidationError("La sortie de l'ancien bien ne peut précéder la facture de reprise.")
    if date_reglement < date_facture:
        raise ValidationError("Le règlement ne peut précéder la facture d'échange.")
    if mode_comptable not in (SortieImmobilisation.HAO, SortieImmobilisation.COURANTE):
        raise ValidationError("Choisissez le régime HAO (81/82) ou courant (654/754).")

    prix_reprise_ht = Decimal(str(prix_reprise_ht or 0))
    montant_tva_reprise = Decimal(str(montant_tva_reprise or 0))
    valeur_nouvelle = Decimal(str(valeur_nouvelle or 0))
    montant_tva_achat = Decimal(str(montant_tva_achat or 0))
    valeur_residuelle = Decimal(str(valeur_residuelle or 0))
    if prix_reprise_ht <= ZERO or valeur_nouvelle <= ZERO:
        raise ValidationError("Le prix de reprise HT et la valeur HT du nouveau bien doivent être positifs.")
    if montant_tva_reprise < ZERO or montant_tva_achat < ZERO:
        raise ValidationError("Les montants de TVA ne peuvent pas être négatifs.")
    if not (reference_reprise or "").strip():
        raise ValidationError("Indiquez la référence de l'acte de reprise de l'ancien bien.")
    if not (reference_facture_nouvelle or "").strip():
        raise ValidationError("Indiquez la facture du nouveau bien.")
    if not (reference_reglement or "").strip():
        raise ValidationError("Indiquez la référence de compensation ou de règlement.")
    if not (designation_nouvelle or "").strip():
        raise ValidationError("Indiquez la désignation du nouveau bien.")

    prefixe_valeur, prefixe_produit, prefixe_creance = (
        ("81", "82", "485") if mode_comptable == SortieImmobilisation.HAO
        else ("654", "754", "414")
    )
    if not compte_valeur_sortie or not compte_valeur_sortie.actif or not compte_valeur_sortie.numero.startswith(prefixe_valeur):
        raise ValidationError(f"Choisissez un compte de sortie actif commençant par {prefixe_valeur}.")
    if not compte_produit_cession or not compte_produit_cession.actif or not compte_produit_cession.numero.startswith(prefixe_produit):
        raise ValidationError(f"Choisissez un compte de produit actif commençant par {prefixe_produit}.")
    if not compte_contrepartie or not compte_contrepartie.actif or not compte_contrepartie.numero.startswith(prefixe_creance):
        raise ValidationError(f"La reprise doit être portée par un compte {prefixe_creance} actif, et non par la trésorerie.")
    if not tiers_acquereur or tiers_acquereur.type_tiers != Tiers.CLIENT or not tiers_acquereur.actif:
        raise ValidationError("L'acquéreur de l'ancien bien doit être un client actif.")
    if montant_tva_reprise > ZERO and (
        not compte_tva_cession or not compte_tva_cession.actif or not compte_tva_cession.numero.startswith("443")
    ):
        raise ValidationError("Choisissez un compte 443 actif pour la TVA de reprise.")
    if not journal_vente or journal_vente.type_journal != Journal.TYPE_VENTE:
        raise ValidationError("Choisissez un journal de ventes.")
    if not journal_sortie or journal_sortie.type_journal != Journal.TYPE_OD:
        raise ValidationError("Choisissez un journal OD pour la sortie de l'ancien bien.")
    if not fournisseur or fournisseur.type_tiers != Tiers.FOURNISSEUR or not fournisseur.actif:
        raise ValidationError("Le vendeur du nouveau bien doit être un fournisseur actif.")
    if not compte_481 or not compte_481.actif or not compte_481.numero.startswith("481"):
        raise ValidationError("Choisissez un compte 481 actif pour le fournisseur d'investissements.")
    if not journal_achat or journal_achat.type_journal != Journal.TYPE_ACHAT:
        raise ValidationError("Choisissez un journal d'achats pour l'acquisition du nouveau bien.")
    if not compte_immobilisation_nouvelle or not compte_immobilisation_nouvelle.actif or compte_immobilisation_nouvelle.classe != 2:
        raise ValidationError("Le nouveau bien doit être imputé à un compte d'immobilisation actif de classe 2.")
    if montant_tva_achat > ZERO and (
        not compte_tva_achat or not compte_tva_achat.actif or not compte_tva_achat.numero.startswith("445")
    ):
        raise ValidationError("Choisissez un compte 445 actif pour la TVA récupérable du nouveau bien.")

    total_reprise = prix_reprise_ht + montant_tva_reprise
    total_nouveau = valeur_nouvelle + montant_tva_achat
    soulte = total_nouveau - total_reprise
    if soulte != ZERO:
        if not journal_reglement or journal_reglement.type_journal != Journal.TYPE_TRESORERIE:
            raise ValidationError("Une soulte à payer ou à recevoir exige un journal de trésorerie.")
        if (
            not journal_reglement.compte_tresorerie_id
            or not journal_reglement.compte_tresorerie.actif
            or journal_reglement.compte_tresorerie.classe != 5
        ):
            raise ValidationError("Le journal de soulte doit être rattaché à un compte de trésorerie actif.")
    elif not journal_reglement or journal_reglement.type_journal != Journal.TYPE_OD:
        raise ValidationError("Sans soulte, choisissez un journal OD pour compenser les comptes 481 et 485/414.")

    arguments_cession = dict(
        utilisateur=utilisateur, mode_comptable=mode_comptable,
        prix_cession=prix_reprise_ht, montant_tva=montant_tva_reprise,
        compte_produit_cession=compte_produit_cession,
        compte_contrepartie=compte_contrepartie, compte_tva=compte_tva_cession,
        tiers=tiers_acquereur, journal_vente=journal_vente,
        reference_document=reference_reprise.strip(), motif=(motif or "").strip(),
    )
    if date_facture < date_sortie:
        sortie = enregistrer_cession(
            ancienne, date_facture, date_sortie, journal_sortie, compte_valeur_sortie,
            **arguments_cession,
        )
    else:
        sortie = comptabiliser_sortie(
            ancienne, SortieImmobilisation.CESSION, date_sortie, journal_sortie,
            compte_valeur_sortie, date_facture=date_facture, **arguments_cession,
        )

    nouvelle = Immobilisation(
        designation=designation_nouvelle.strip()[:150],
        reference_serie=(reference_serie or "").strip(),
        emplacement=(emplacement or "").strip(),
        date_acquisition=date_facture, date_mise_en_service=date_mise_en_service,
        valeur_origine=valeur_nouvelle, valeur_residuelle=valeur_residuelle,
        duree_mois=duree_mois, mode_amortissement=mode_amortissement,
        unite_oeuvre_libelle=(unite_oeuvre_libelle or "").strip(),
        unites_oeuvre_prevues=unites_oeuvre_prevues,
        compte_immobilisation=compte_immobilisation_nouvelle,
        compte_amortissement=compte_amortissement, compte_dotation=compte_dotation,
        journal=journal_amortissement, vehicule=vehicule, cree_par=utilisateur,
    )
    nouvelle.full_clean()
    nouvelle.save()

    axe_nouvelle = {}
    if vehicule is not None:
        axe_nouvelle = {"vehicule": vehicule, "section": vehicule.section}
    lignes_acquisition = [
        {"compte": compte_immobilisation_nouvelle, "debit": valeur_nouvelle, **axe_nouvelle},
    ]
    if montant_tva_achat:
        lignes_acquisition.append({"compte": compte_tva_achat, "debit": montant_tva_achat})
    lignes_acquisition.append({"compte": compte_481, "credit": total_nouveau, "tiers": fournisseur})
    ecriture_acquisition = creer_ecriture(
        journal_achat, date_facture,
        f"Acquisition par échange {nouvelle.numero} — {nouvelle.designation}",
        lignes_acquisition, reference=reference_facture_nouvelle.strip(),
        origine=f"EI:{ancienne.uid.hex}:{date_facture:%y%m%d}",
    )
    nouvelle.ecriture_acquisition = ecriture_acquisition
    nouvelle.save(update_fields=["ecriture_acquisition"])

    lignes_reglement = [
        {"compte": compte_481, "debit": total_nouveau, "tiers": fournisseur},
        {"compte": sortie.compte_contrepartie, "credit": total_reprise, "tiers": sortie.tiers},
    ]
    if soulte > ZERO:
        lignes_reglement.append({"compte": journal_reglement.compte_tresorerie, "credit": soulte})
    elif soulte < ZERO:
        lignes_reglement.append({"compte": journal_reglement.compte_tresorerie, "debit": -soulte})
    ecriture_reglement = creer_ecriture(
        journal_reglement, date_reglement,
        f"Compensation échange {ancienne.numero} / {nouvelle.numero}",
        lignes_reglement, reference=reference_reglement.strip(),
        origine=f"ER:{ancienne.uid.hex}:{date_reglement:%y%m%d}",
    )

    echange = EchangeImmobilisation(
        ancienne_sortie=sortie, immobilisation_nouvelle=nouvelle,
        fournisseur=fournisseur, compte_481=compte_481,
        compte_tva_achat=compte_tva_achat, montant_tva_achat=montant_tva_achat,
        journal_achat=journal_achat, journal_reglement=journal_reglement,
        date_reglement=date_reglement,
        reference_facture_nouvelle=reference_facture_nouvelle.strip(),
        reference_reglement=reference_reglement.strip(), soulte_ttc=soulte,
        ecriture_acquisition=ecriture_acquisition, ecriture_reglement=ecriture_reglement,
        cree_par=utilisateur,
    )
    echange.full_clean()
    echange.save()
    return echange



class EngagementPlusValueReinvestissement(models.Model):
    """Engagement fiscal facultatif de réemploi d'une plus-value de cession."""

    sortie = models.ForeignKey(
        SortieImmobilisation, on_delete=models.PROTECT, related_name="engagements_plus_value",
    )
    date_constitution = models.DateField()
    date_limite_remploi = models.DateField()
    montant_engage = models.DecimalField(max_digits=14, decimal_places=0)
    reference_fiscale = models.CharField(max_length=200)
    eligibilite_fiscale_confirmee = models.BooleanField(default=False)
    compte_851 = models.ForeignKey("comptabilite.Compte", on_delete=models.PROTECT, related_name="+")
    compte_152 = models.ForeignKey("comptabilite.Compte", on_delete=models.PROTECT, related_name="+")
    compte_861 = models.ForeignKey("comptabilite.Compte", on_delete=models.PROTECT, related_name="+")
    journal = models.ForeignKey("comptabilite.Journal", on_delete=models.PROTECT, related_name="+")
    ecriture_constitution = models.OneToOneField(
        "comptabilite.Ecriture", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date_constitution", "pk"]
        verbose_name = "Engagement de réinvestissement de plus-value"
        verbose_name_plural = "Engagements de réinvestissement de plus-value"
        constraints = [
            models.UniqueConstraint(fields=["sortie"], name="garage_pv_eng_sortie_uq"),
        ]

    def __str__(self):
        return f"Réemploi {self.sortie.immobilisation.numero} — {self.montant_engage:,.0f} FCFA"

    @property
    def montant_affecte(self):
        return sum(self.affectations.values_list("montant_remploye", flat=True), ZERO)

    @property
    def montant_non_remploye(self):
        if ReprisePlusValueNonRemploi.objects.filter(engagement_id=self.pk).exists():
            return ZERO
        return max(ZERO, self.montant_engage - self.montant_affecte)

    @property
    def montant_repris(self):
        reprises_amortissement = sum(
            ReprisePlusValueAmortissement.objects.filter(
                affectation__engagement_id=self.pk,
            ).values_list("montant", flat=True),
            ZERO,
        )
        reprise_non_remploi = ReprisePlusValueNonRemploi.objects.filter(
            engagement_id=self.pk,
        ).values_list("montant", flat=True).first() or ZERO
        return reprises_amortissement + reprise_non_remploi

    @property
    def solde(self):
        return max(ZERO, self.montant_engage - self.montant_repris)

    def clean(self):
        erreurs = {}
        if self.sortie_id:
            sortie = self.sortie
            if sortie.type_sortie != SortieImmobilisation.CESSION:
                erreurs["sortie"] = "Seule une cession d'immobilisation peut ouvrir un engagement de réemploi."
            if not sortie.ecriture_vente_id or not sortie.ecriture_sortie_id:
                erreurs["sortie"] = "La facture et la sortie OD doivent être comptabilisées avant l'engagement."
            if sortie.resultat_cession <= ZERO:
                erreurs["montant_engage"] = "La cession ne dégage aucune plus-value positive à réinvestir."
            if self.date_constitution and sortie.date_sortie:
                from apps.core.models import Exercice

                exercice_cession = Exercice.pour_date(sortie.date_sortie)
                exercice_constitution = Exercice.pour_date(self.date_constitution)
                if exercice_cession.pk != exercice_constitution.pk:
                    erreurs["date_constitution"] = "La constitution doit intervenir dans l'exercice de la cession."
                elif self.date_constitution != exercice_cession.date_fin:
                    erreurs["date_constitution"] = "L'engagement doit être constitué à la clôture de l'exercice de cession."
        if self.date_constitution and self.date_limite_remploi:
            if self.date_limite_remploi <= self.date_constitution:
                erreurs["date_limite_remploi"] = "La date limite doit être postérieure à la clôture de constitution."
        if self.montant_engage <= ZERO:
            erreurs["montant_engage"] = "Le montant engagé doit être strictement positif."
        if self.sortie_id and self.montant_engage > max(ZERO, self.sortie.resultat_cession):
            erreurs["montant_engage"] = "Le montant engagé ne peut dépasser la plus-value comptable de la cession."
        if not self.eligibilite_fiscale_confirmee:
            erreurs["eligibilite_fiscale_confirmee"] = (
                "Confirmez l'éligibilité du dispositif après validation de la législation fiscale applicable."
            )
        if not (self.reference_fiscale or "").strip():
            erreurs["reference_fiscale"] = "Indiquez le texte fiscal, la décision ou l'avis qui autorise le réemploi."
        for champ, prefixe in (("compte_851", "851"), ("compte_152", "152"), ("compte_861", "861")):
            compte = getattr(self, champ, None)
            if compte is None or not compte.actif or not compte.numero.startswith(prefixe):
                erreurs[champ] = f"Choisissez un compte actif commençant par {prefixe}."
        if self.journal_id and self.journal.type_journal != "OD":
            erreurs["journal"] = "La provision et ses reprises doivent passer dans un journal OD."
        if self.ecriture_constitution_id and not self.ecriture_constitution.equilibree:
            erreurs["ecriture_constitution"] = "L'écriture de constitution doit être équilibrée."
        if erreurs:
            raise ValidationError(erreurs)


class AffectationPlusValueReinvestissement(models.Model):
    """Part de l'engagement affectée à un nouvel actif amortissable."""

    engagement = models.ForeignKey(
        EngagementPlusValueReinvestissement, on_delete=models.PROTECT, related_name="affectations",
    )
    immobilisation_nouvelle = models.ForeignKey(
        Immobilisation, on_delete=models.PROTECT, related_name="remplois_plus_value",
    )
    date_remploi = models.DateField()
    montant_remploye = models.DecimalField(max_digits=14, decimal_places=0)
    reference_remploi = models.CharField(max_length=50)
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date_remploi", "pk"]
        verbose_name = "Affectation d'une plus-value réinvestie"
        verbose_name_plural = "Affectations de plus-values réinvesties"
        constraints = [
            models.UniqueConstraint(
                fields=["immobilisation_nouvelle"], name="garage_pv_aff_asset_uq",
            ),
        ]

    def __str__(self):
        return f"{self.immobilisation_nouvelle.numero} — {self.montant_remploye:,.0f} FCFA"

    @property
    def montant_repris(self):
        return sum(self.reprises.values_list("montant", flat=True), ZERO)

    @property
    def solde(self):
        return max(ZERO, self.montant_remploye - self.montant_repris)

    def clean(self):
        erreurs = {}
        if self.montant_remploye <= ZERO:
            erreurs["montant_remploye"] = "Le montant réinvesti doit être strictement positif."
        if not (self.reference_remploi or "").strip():
            erreurs["reference_remploi"] = "Indiquez la facture ou la pièce d'acquisition du nouvel actif."
        if self.engagement_id and self.immobilisation_nouvelle_id:
            engagement = self.engagement
            nouvelle = self.immobilisation_nouvelle
            if nouvelle.reprise_sage_a_rapprocher:
                erreurs["immobilisation_nouvelle"] = (
                    "Rapprochez les soldes d'ouverture 2/28/29 avant d'affecter une plus-value à ce bien."
                )
            if ReprisePlusValueNonRemploi.objects.filter(engagement_id=engagement.pk).exists():
                erreurs["engagement"] = "L'engagement a déjà été repris pour absence de réemploi."
            if nouvelle.pk == engagement.sortie.immobilisation_id:
                erreurs["immobilisation_nouvelle"] = "L'ancien bien cédé ne peut pas être son propre remploi."
            if AffectationPlusValueReinvestissement.objects.exclude(pk=self.pk).filter(
                immobilisation_nouvelle_id=nouvelle.pk,
            ).exists():
                erreurs["immobilisation_nouvelle"] = (
                    "Cet actif est déjà affecté à un autre engagement de réemploi."
                )
            if not nouvelle.ecriture_acquisition_id:
                erreurs["immobilisation_nouvelle"] = "Le nouvel actif doit être lié à une écriture d'acquisition."
            elif not nouvelle.ecriture_acquisition.equilibree:
                erreurs["immobilisation_nouvelle"] = "L'écriture d'acquisition du nouvel actif doit être équilibrée."
            if not nouvelle.date_mise_en_service or not nouvelle.duree_mois:
                erreurs["immobilisation_nouvelle"] = "Le nouvel actif doit disposer d'un plan d'amortissement complet."
            if nouvelle.dotations.exists():
                erreurs["immobilisation_nouvelle"] = "Affectez le remploi avant la première dotation du nouvel actif."
            if nouvelle.ajustements_depreciation.exists():
                erreurs["immobilisation_nouvelle"] = "Un actif déjà déprécié ne peut pas recevoir cette affectation automatique."
            if SortieImmobilisation.objects.filter(immobilisation=nouvelle).exists():
                erreurs["immobilisation_nouvelle"] = "Un actif déjà sorti ne peut pas recevoir un remploi."
            if nouvelle.valeur_origine - nouvelle.valeur_residuelle < self.montant_remploye:
                erreurs["montant_remploye"] = "Le remploi dépasse la base amortissable du nouvel actif."
            if self.date_remploi != nouvelle.date_acquisition:
                erreurs["date_remploi"] = "La date de remploi doit correspondre à la date d'acquisition du nouvel actif."
            if self.date_remploi < engagement.sortie.date_sortie:
                erreurs["date_remploi"] = "Le nouvel actif a été acquis avant la cession génératrice de la plus-value."
            if self.date_remploi > engagement.date_limite_remploi:
                erreurs["date_remploi"] = "L'acquisition du nouvel actif dépasse la date limite de réemploi."
            deja_affecte = sum(
                engagement.affectations.exclude(pk=self.pk).values_list("montant_remploye", flat=True),
                ZERO,
            )
            if deja_affecte + self.montant_remploye > engagement.montant_engage:
                erreurs["montant_remploye"] = "Les affectations cumulées dépassent l'engagement constitué."
        if erreurs:
            raise ValidationError(erreurs)


class ReprisePlusValueAmortissement(models.Model):
    """Reprise annuelle de la provision au rythme de l'écart d'amortissement."""

    affectation = models.ForeignKey(
        AffectationPlusValueReinvestissement, on_delete=models.PROTECT, related_name="reprises",
    )
    dotation = models.ForeignKey(
        DotationAmortissement, on_delete=models.PROTECT, related_name="reprises_plus_value",
    )
    montant = models.DecimalField(max_digits=14, decimal_places=0)
    ecriture = models.OneToOneField("comptabilite.Ecriture", on_delete=models.PROTECT, related_name="+")
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["dotation__date_fin", "pk"]
        verbose_name = "Reprise de plus-value par amortissement"
        verbose_name_plural = "Reprises de plus-value par amortissement"
        constraints = [
            models.UniqueConstraint(fields=["dotation"], name="garage_pv_reprise_dot_uq"),
        ]

    def clean(self):
        erreurs = {}
        if self.montant <= ZERO:
            erreurs["montant"] = "La reprise doit être strictement positive."
        if self.affectation_id and self.dotation_id:
            if self.dotation.immobilisation_id != self.affectation.immobilisation_nouvelle_id:
                erreurs["dotation"] = "La dotation doit appartenir au nouvel actif concerné."
        if self.ecriture_id and not self.ecriture.equilibree:
            erreurs["ecriture"] = "L'écriture de reprise doit être équilibrée."
        if erreurs:
            raise ValidationError(erreurs)


class ReprisePlusValueNonRemploi(models.Model):
    """Reprise de la part non affectée lorsque le délai fiscal est expiré."""

    engagement = models.ForeignKey(
        EngagementPlusValueReinvestissement, on_delete=models.PROTECT, related_name="reprises_non_remploi",
    )
    date_reprise = models.DateField()
    montant = models.DecimalField(max_digits=14, decimal_places=0)
    reference = models.CharField(max_length=50)
    ecriture = models.OneToOneField("comptabilite.Ecriture", on_delete=models.PROTECT, related_name="+")
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date_reprise", "pk"]
        verbose_name = "Reprise de plus-value non réinvestie"
        verbose_name_plural = "Reprises de plus-values non réinvesties"
        constraints = [
            models.UniqueConstraint(fields=["engagement"], name="garage_pv_nonremploi_uq"),
        ]

    def clean(self):
        erreurs = {}
        if self.date_reprise < self.engagement.date_limite_remploi:
            erreurs["date_reprise"] = "La reprise pour absence de réemploi ne peut précéder la date limite."
        if self.montant <= ZERO:
            erreurs["montant"] = "Le montant de reprise doit être strictement positif."
        if not (self.reference or "").strip():
            erreurs["reference"] = "Indiquez la référence de la décision de reprise."
        if self.ecriture_id and not self.ecriture.equilibree:
            erreurs["ecriture"] = "L'écriture de reprise doit être équilibrée."
        if erreurs:
            raise ValidationError(erreurs)


@transaction.atomic
def constituer_engagement_plus_value(
    sortie, date_constitution, date_limite_remploi, montant_engage,
    compte_851, compte_152, compte_861, journal, reference_fiscale,
    eligibilite_fiscale_confirmee=False, utilisateur=None,
):
    """Constitue 851/152 à la clôture de l'exercice de cession, sur validation fiscale explicite."""
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(sortie, "pk", sortie)
    sortie = SortieImmobilisation.objects.select_for_update().select_related("immobilisation").get(pk=pk)
    if EngagementPlusValueReinvestissement.objects.filter(sortie=sortie).exists():
        raise ValidationError("Un engagement de réemploi existe déjà pour cette cession.")
    montant = Decimal(str(montant_engage or 0))
    engagement = EngagementPlusValueReinvestissement(
        sortie=sortie, date_constitution=date_constitution,
        date_limite_remploi=date_limite_remploi, montant_engage=montant,
        reference_fiscale=(reference_fiscale or "").strip(),
        eligibilite_fiscale_confirmee=bool(eligibilite_fiscale_confirmee),
        compte_851=compte_851, compte_152=compte_152, compte_861=compte_861,
        journal=journal, cree_par=utilisateur,
    )
    engagement.full_clean(exclude=["ecriture_constitution"])
    ecriture = creer_ecriture(
        journal, date_constitution,
        f"Engagement de réemploi de plus-value {sortie.immobilisation.numero}",
        [
            {"compte": compte_851, "debit": montant},
            {"compte": compte_152, "credit": montant},
        ],
        reference=f"PV-{sortie.immobilisation.numero}-{date_constitution:%Y%m%d}",
        origine=f"PVRC:{sortie.immobilisation.uid.hex}:{date_constitution:%y%m%d}",
    )
    engagement.ecriture_constitution = ecriture
    engagement.full_clean()
    engagement.save()
    return engagement


@transaction.atomic
def affecter_remploi_plus_value(engagement, immobilisation_nouvelle, montant_remploye, reference_remploi, utilisateur=None):
    """Affecte une partie de l'engagement à un actif acquis dans le délai et avant sa première dotation."""
    pk_engagement = getattr(engagement, "pk", engagement)
    pk_immobilisation = getattr(immobilisation_nouvelle, "pk", immobilisation_nouvelle)
    engagement = EngagementPlusValueReinvestissement.objects.select_for_update().get(pk=pk_engagement)
    nouvelle = Immobilisation.objects.select_for_update().get(pk=pk_immobilisation)
    affectation = AffectationPlusValueReinvestissement(
        engagement=engagement, immobilisation_nouvelle=nouvelle,
        date_remploi=nouvelle.date_acquisition,
        montant_remploye=Decimal(str(montant_remploye or 0)),
        reference_remploi=(reference_remploi or "").strip(), cree_par=utilisateur,
    )
    affectation.full_clean()
    affectation.save()
    return affectation


@transaction.atomic
def comptabiliser_reprise_non_remploi(engagement, date_reprise, reference, utilisateur=None):
    """Reprend la fraction non affectée après expiration du délai fiscal saisi."""
    from apps.comptabilite.services import creer_ecriture
    from apps.core.models import Exercice

    pk = getattr(engagement, "pk", engagement)
    engagement = EngagementPlusValueReinvestissement.objects.select_for_update().select_related(
        "sortie__immobilisation", "compte_152", "compte_861", "journal",
    ).get(pk=pk)
    if ReprisePlusValueNonRemploi.objects.filter(engagement=engagement).exists():
        raise ValidationError("La fraction non réinvestie a déjà été reprise.")
    if date_reprise < engagement.date_limite_remploi:
        raise ValidationError("La date de reprise doit atteindre la date limite de réemploi.")
    Exercice.pour_date(date_reprise)
    montant = engagement.montant_non_remploye
    if montant <= ZERO:
        raise ValidationError("Aucun montant non réinvesti ne reste à reprendre.")
    reference = (reference or "").strip()
    if not reference:
        raise ValidationError("Indiquez la référence de la décision de reprise.")
    ecriture = creer_ecriture(
        engagement.journal, date_reprise,
        f"Reprise de plus-value non réinvestie {engagement.sortie.immobilisation.numero}",
        [
            {"compte": engagement.compte_152, "debit": montant},
            {"compte": engagement.compte_861, "credit": montant},
        ],
        reference=reference,
        origine=f"PVNR:{engagement.sortie.immobilisation.uid.hex}:{date_reprise:%y%m%d}",
    )
    reprise = ReprisePlusValueNonRemploi(
        engagement=engagement, date_reprise=date_reprise, montant=montant,
        reference=reference, ecriture=ecriture, cree_par=utilisateur,
    )
    reprise.full_clean()
    reprise.save()
    return reprise


def _comptabiliser_reprise_plus_value_dotation(dotation, utilisateur=None):
    """Reprend 152/861 selon l'écart cumulé entre amortissement normal et base réduite."""
    from apps.comptabilite.services import creer_ecriture

    allocation = AffectationPlusValueReinvestissement.objects.select_for_update().select_related(
        "engagement__compte_152", "engagement__compte_861", "engagement__journal",
    ).filter(immobilisation_nouvelle=dotation.immobilisation).first()
    if allocation is None or allocation.solde <= ZERO:
        return None
    fiche = dotation.immobilisation
    if fiche.ajustements_depreciation.exists():
        raise ValidationError(
            "Une dépréciation est en cours sur le nouvel actif : la reprise fiscale du remploi "
            "doit être recalculée avant de poursuivre les dotations."
        )
    if dotation.date_debut < allocation.date_remploi:
        raise ValidationError("La dotation précède la date d'acquisition retenue pour le remploi.")

    base_reduite = fiche.valeur_origine - fiche.valeur_residuelle - allocation.montant_remploye
    if base_reduite < ZERO:
        raise ValidationError("Le montant réinvesti dépasse la base amortissable du nouvel actif.")
    if fiche.mode_amortissement == Immobilisation.UNITE_OEUVRE:
        total_unites = fiche.unites_oeuvre_prevues or ZERO
        if total_unites <= ZERO:
            raise ValidationError("Configurez les unités d'œuvre du nouvel actif.")
        unites_cumulees = sum(
            (d.unites_oeuvre_consommees or ZERO for d in fiche.dotations.all()),
            ZERO,
        )
        reduced_cumul = _arrondir_fcfa(
            base_reduite * min(unites_cumulees, total_unites) / total_unites
        )
    else:
        copie = copy.copy(fiche)
        copie.pk = None
        copie._state.adding = True
        copie.valeur_origine = fiche.valeur_origine - allocation.montant_remploye
        reduced_cumul = _cumul_theorique(
            copie, dotation.date_fin + timedelta(days=1),
        )

    amortissement_cumule = fiche.amortissements_cumules
    cible_cumulee = max(ZERO, amortissement_cumule - reduced_cumul)
    deja_repris = allocation.montant_repris
    montant = min(max(ZERO, cible_cumulee - deja_repris), allocation.solde)
    if montant <= ZERO:
        return None

    engagement = allocation.engagement
    ecriture = creer_ecriture(
        engagement.journal, dotation.date_fin,
        f"Reprise de plus-value réinvestie {fiche.numero}",
        [
            {"compte": engagement.compte_152, "debit": montant},
            {"compte": engagement.compte_861, "credit": montant},
        ],
        reference=f"{fiche.numero}-{dotation.date_fin:%Y%m%d}-PV",
        origine=f"PVRA:{fiche.uid.hex}:{dotation.date_fin:%y%m%d}",
    )
    reprise = ReprisePlusValueAmortissement(
        affectation=allocation, dotation=dotation, montant=montant,
        ecriture=ecriture, cree_par=utilisateur,
    )
    reprise.full_clean()
    reprise.save()
    return reprise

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
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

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
    if quantite > a.quantite:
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

    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    site_origine = models.CharField(max_length=10, blank=True, editable=False)
    numero = models.CharField(max_length=30, unique=True, blank=True)
    designation = models.CharField("Désignation", max_length=150)
    reference_serie = models.CharField("Référence / numéro de série", max_length=100, blank=True)
    emplacement = models.CharField(max_length=100, blank=True)
    date_acquisition = models.DateField()
    date_mise_en_service = models.DateField(null=True, blank=True)
    valeur_origine = models.DecimalField("Valeur d'origine (FCFA)", max_digits=14, decimal_places=0)
    valeur_residuelle = models.DecimalField("Valeur résiduelle (FCFA)", max_digits=14, decimal_places=0, default=ZERO)
    duree_mois = models.PositiveIntegerField("Durée d'utilisation (mois)", null=True, blank=True)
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
        if self.compte_immobilisation_id and self.compte_immobilisation.classe != 2:
            erreurs["compte_immobilisation"] = "Le compte d'immobilisation doit appartenir à la classe 2."
        if self.compte_amortissement_id and not self.compte_amortissement.numero.startswith("28"):
            erreurs["compte_amortissement"] = "Le compte d'amortissement cumulé doit commencer par 28."
        if self.compte_dotation_id and not self.compte_dotation.numero.startswith("68"):
            erreurs["compte_dotation"] = "Le compte de dotation doit commencer par 68."
        if self.journal_id and self.journal.type_journal != "OD":
            erreurs["journal"] = "Les dotations doivent être passées dans un journal d'opérations diverses."
        configuration = any((
            self.date_mise_en_service, self.duree_mois, self.compte_amortissement_id,
            self.compte_dotation_id, self.journal_id,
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
    def valeur_nette_comptable(self):
        return max(ZERO, self.valeur_origine - self.amortissements_cumules)


class DotationAmortissement(models.Model):
    immobilisation = models.ForeignKey(Immobilisation, on_delete=models.PROTECT, related_name="dotations")
    date_debut = models.DateField()
    date_fin = models.DateField("Fin de période (incluse)")
    montant = models.DecimalField(max_digits=14, decimal_places=0)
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
        if self.date_fin < self.date_debut:
            raise ValidationError({"date_fin": "La fin de période précède son début."})
        if self.montant <= ZERO:
            raise ValidationError({"montant": "Une dotation comptabilisée doit être positive."})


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


def _cumul_theorique(immobilisation, date_exclusive):
    debut = immobilisation.date_mise_en_service
    fin = date_fin_amortissement(immobilisation)
    jours_total = (fin - debut).days
    if jours_total <= 0:
        raise ValidationError("La période d'amortissement doit contenir au moins un jour.")
    jours = max(0, min((date_exclusive - debut).days, jours_total))
    base = immobilisation.valeur_origine - immobilisation.valeur_residuelle
    return _arrondir_fcfa(base * Decimal(jours) / Decimal(jours_total))


def calculer_dotation(immobilisation, date_debut, date_fin):
    """Calcule le linéaire au prorata des jours calendaires, sans créer d'écriture."""
    if not date_debut or not date_fin or date_fin < date_debut:
        raise ValidationError("Indiquez une période valide.")
    if not immobilisation.date_mise_en_service or not immobilisation.duree_mois:
        raise ValidationError("Configurez d'abord la mise en service et la durée.")
    fin_exclusive = date_fin_amortissement(immobilisation)
    if date_debut < immobilisation.date_mise_en_service:
        raise ValidationError("La période précède la mise en service.")
    if date_fin >= fin_exclusive:
        raise ValidationError("La période dépasse la fin d'amortissement.")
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
def comptabiliser_dotation(immobilisation, date_debut, date_fin, utilisateur=None):
    """Passe une dotation unique, consécutive et équilibrée dans le journal OD choisi."""
    from apps.comptabilite.models import Journal
    from apps.comptabilite.services import creer_ecriture

    pk = getattr(immobilisation, "pk", immobilisation)
    fiche = Immobilisation.objects.select_for_update().select_related(
        "compte_immobilisation", "compte_amortissement", "compte_dotation", "journal", "vehicule",
    ).get(pk=pk)
    fiche.full_clean()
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
    montant = calculer_dotation(fiche, date_debut, date_fin)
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
        montant=montant, ecriture=ecriture, cree_par=utilisateur,
    )
    dotation.full_clean()
    dotation.save()
    return dotation

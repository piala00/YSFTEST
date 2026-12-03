"""Gestion unitaire des pneus : stock, montage, démontage et traçabilité kilométrique."""
import uuid
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import Sequence

POSITIONS = [
    ("AV_G", "Avant gauche"), ("AV_D", "Avant droit"),
    ("AR_G", "Arrière gauche"), ("AR_D", "Arrière droit"),
    ("AR_INT_G", "Arrière intérieur gauche"), ("AR_INT_D", "Arrière intérieur droit"),
    ("AR_EXT_G", "Arrière extérieur gauche"), ("AR_EXT_D", "Arrière extérieur droit"),
    ("SECOURS", "Roue de secours"),
]

class HistoriquePneuQuerySet(models.QuerySet):
    """Interdit les mutations/suppressions en masse qui contournent save()/delete()."""

    def update(self, **kwargs):
        raise ValidationError("L'historique des pneus est immuable ; ajoutez un nouvel événement.")

    def delete(self):
        raise ValidationError("L'historique des pneus est immuable ; aucune suppression en masse n'est autorisée.")


class HistoriquePneuManager(models.Manager.from_queryset(HistoriquePneuQuerySet)):
    pass


class Pneu(models.Model):
    STOCK, USAGE, MONTE, REFORME = "STOCK", "USAGE", "MONTE", "REFORME"
    STATUTS = [(STOCK, "Neuf en stock"), (USAGE, "Déposé / réutilisable"),
               (MONTE, "Monté"), (REFORME, "Réformé")]
    POSITIONS = POSITIONS

    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    site_origine = models.CharField(max_length=10, blank=True, editable=False)
    numero = models.CharField(max_length=30, unique=True, blank=True)
    numero_serie = models.CharField("Numéro de série", max_length=100, unique=True)
    marque = models.CharField(max_length=60, blank=True)
    modele = models.CharField("Modèle", max_length=60, blank=True)
    dimension = models.CharField(max_length=40)
    date_achat = models.DateField(default=timezone.localdate)
    prix_achat = models.DecimalField("Coût d'achat (FCFA)", max_digits=14, decimal_places=0, default=0)
    statut = models.CharField(max_length=10, choices=STATUTS, default=STOCK)
    position = models.CharField(max_length=12, choices=POSITIONS, blank=True)
    date_pose = models.DateField(null=True, blank=True)
    kilometrage_pose = models.PositiveBigIntegerField(null=True, blank=True)
    kilometrage_cumule = models.PositiveBigIntegerField(default=0)
    seuil_remplacement_mm = models.DecimalField(
        "Seuil d'alerte d'usure (mm)", max_digits=4, decimal_places=1, default=Decimal("3.0"),
        validators=[MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("99.9"))],
        help_text="Seuil opérationnel interne, configurable par pneu ; ce n'est pas une limite réglementaire.",
    )
    comptabilise = models.BooleanField(default=False)
    article = models.ForeignKey("garage.ArticleMagasin", on_delete=models.PROTECT, related_name="pneus_individuels")
    vehicule = models.ForeignKey(
        "transport.Vehicule", null=True, blank=True, on_delete=models.PROTECT, related_name="pneus_montes",
    )
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["statut", "numero"]
        verbose_name = "Pneu"
        verbose_name_plural = "Parc des pneus"

    def __str__(self):
        return f"{self.numero} · {self.dimension} · {self.numero_serie}"

    @property
    def dernier_controle_usure(self):
        controles = getattr(self, "_controles_usure_prefetch", None)
        if controles is not None:
            return controles[0] if controles else None
        return self.controles_usure.order_by("-date", "-pk").first()

    @property
    def alerte_remplacement(self):
        dernier = self.dernier_controle_usure
        return bool(dernier and dernier.alerte_remplacement)

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = Sequence.piece("PNEU", self.date_achat.year)
        super().save(*args, **kwargs)

    def clean(self):
        erreurs = {}
        if self.article_id and self.article.categorie != "PNEU":
            erreurs["article"] = "L'article associé doit être de catégorie Pneu."
        if self.statut == self.MONTE:
            if not all((self.vehicule_id, self.position, self.date_pose, self.kilometrage_pose is not None)):
                erreurs["statut"] = "Un pneu monté doit avoir un véhicule, une position, une date et un kilométrage."
        elif any((self.vehicule_id, self.position, self.date_pose, self.kilometrage_pose is not None)):
            erreurs["statut"] = "Un pneu non monté ne doit conserver aucune affectation courante."
        if self.date_pose and self.date_pose < self.date_achat:
            erreurs["date_pose"] = "La pose ne peut précéder l'achat."
        if self.statut == self.STOCK and self.comptabilise:
            erreurs["comptabilise"] = "Un pneu neuf en stock ne peut pas être déjà sorti comptablement."
        if erreurs:
            raise ValidationError(erreurs)

    def _verifier_local(self):
        if self._state.db not in (None, "default"):
            raise ValidationError("Cette copie du dossier est réservée à la lecture. Ouvrez le dossier de saisie.")
        from apps.core.synchronisation import verifier_saisie
        from apps.transport.models import _proprietaire
        verifier_saisie("la saisie du garage")
        if self.site_origine:
            _proprietaire(self, f"pneu {self.numero}")

    @transaction.atomic
    def enregistrer(self, utilisateur=None):
        """Réserve une unité de l'article PNEU sans la sortir avant le premier montage."""
        from .models_magasin import ArticleMagasin

        self._verifier_local()
        if self.pk:
            raise ValidationError("Ce pneu est déjà enregistré.")
        if not self.article_id:
            raise ValidationError("Choisissez l'article de stock correspondant au pneu.")
        article = ArticleMagasin.objects.select_for_update().get(pk=self.article_id)
        if article.categorie != ArticleMagasin.PNEU or not article.actif:
            raise ValidationError("Choisissez un article Pneu actif.")
        reserves = Pneu.objects.filter(article=article, statut=self.STOCK, comptabilise=False).count()
        if Decimal(reserves + 1) > article.quantite:
            raise ValidationError(
                f"{article.designation} : aucun pneu libre à individualiser "
                f"({reserves} déjà réservé(s), {article.quantite.normalize()} en stock)."
            )
        if not self.prix_achat:
            self.prix_achat = article.cout_moyen.quantize(Decimal("1"))
        self.cree_par = self.cree_par or utilisateur
        self.full_clean()
        self.save()
        MouvementPneu.objects.create(
            pneu=self, type=MouvementPneu.RECEPTION, date=self.date_achat,
            motif="Individualisation d'un pneu neuf en stock", cree_par=utilisateur,
        )
        return self

    @transaction.atomic
    def monter(self, vehicule, position, date=None, kilometrage=None, motif="", utilisateur=None):
        """Monte le pneu ; la sortie magasin et sa charge véhicule ne sont comptabilisées qu'une fois."""
        from apps.transport.models import Vehicule
        from .models_magasin import ArticleMagasin, sortir

        self._verifier_local()
        if self.pk is None:
            raise ValidationError("Enregistrez le pneu avant son montage.")
        date = date or timezone.localdate()
        if position not in dict(self.POSITIONS):
            raise ValidationError("Choisissez une position de montage reconnue.")
        if kilometrage is None or int(kilometrage) < 0:
            raise ValidationError("Indiquez le kilométrage du véhicule au montage.")
        # Ordre de verrouillage commun : article, pneu, véhicule.
        article = ArticleMagasin.objects.select_for_update().get(pk=self.article_id)
        pneu = Pneu.objects.select_for_update().get(pk=self.pk)
        pneu._verifier_local()
        if article.categorie != ArticleMagasin.PNEU:
            raise ValidationError("L'article associé n'est plus de catégorie Pneu.")
        if pneu.statut not in (self.STOCK, self.USAGE):
            raise ValidationError("Seul un pneu neuf ou déposé peut être monté.")
        if pneu.statut == self.STOCK and not article.actif:
            raise ValidationError("L'article de stock est inactif ; montage d'un pneu neuf refusé.")
        if date < pneu.date_achat:
            raise ValidationError("La date de pose ne peut précéder l'achat.")
        dernier = MouvementPneu.objects.filter(pneu=pneu).order_by("-pk").first()
        if dernier and date < dernier.date:
            raise ValidationError("La date de pose ne peut précéder le dernier mouvement du pneu.")
        vehicule_id = getattr(vehicule, "pk", vehicule)
        dernier_vehicule = MouvementPneu.objects.filter(
            pneu=pneu, vehicule_id=vehicule_id, kilometrage__isnull=False,
        ).order_by("-pk").first()
        if dernier_vehicule and int(kilometrage) < dernier_vehicule.kilometrage:
            raise ValidationError(
                f"Le compteur est inférieur au dernier relevé de ce véhicule ({dernier_vehicule.kilometrage} km)."
            )
        vehicule = Vehicule.objects.select_for_update().get(pk=vehicule_id)
        if not vehicule.actif:
            raise ValidationError("Un véhicule inactif ne peut recevoir un pneu.")
        if Pneu.objects.filter(statut=self.MONTE, vehicule=vehicule, position=position).exclude(pk=pneu.pk).exists():
            raise ValidationError("Cette position est déjà occupée par un autre pneu.")
        mouvement_magasin = None
        if pneu.statut == self.STOCK:
            if pneu.comptabilise:
                raise ValidationError("Ce pneu neuf a déjà été sorti comptablement.")
            pneu.comptabilise = True
            pneu.save(update_fields=["comptabilise"])
            mouvement_magasin = sortir(
                article, 1, vehicule, motif or f"Montage pneu {pneu.numero}",
                date=date, utilisateur=utilisateur,
            )
        elif not pneu.comptabilise:
            raise ValidationError("L'historique comptable du pneu est incohérent ; montage refusé.")
        pneu.statut, pneu.vehicule, pneu.position = self.MONTE, vehicule, position
        pneu.date_pose, pneu.kilometrage_pose = date, int(kilometrage)
        pneu.save(update_fields=["statut", "vehicule", "position", "date_pose", "kilometrage_pose", "comptabilise"])
        MouvementPneu.objects.create(
            pneu=pneu, type=MouvementPneu.POSE, date=date, kilometrage=int(kilometrage),
            vehicule=vehicule, position=position, motif=motif,
            ecriture=mouvement_magasin.ecriture if mouvement_magasin else None, cree_par=utilisateur,
        )
        self.refresh_from_db()
        return self

    @transaction.atomic
    def demonter(self, date=None, kilometrage=None, motif="", utilisateur=None):
        """Dépose un pneu et cumule les kilomètres réellement parcourus sur cette période."""
        from apps.transport.models import Vehicule

        self._verifier_local()
        if self.pk is None:
            raise ValidationError("Enregistrez le pneu avant son démontage.")
        pneu = Pneu.objects.select_for_update().get(pk=self.pk)
        pneu._verifier_local()
        if pneu.statut != self.MONTE or not pneu.vehicule_id:
            raise ValidationError("Ce pneu n'est pas monté.")
        date = date or timezone.localdate()
        dernier = MouvementPneu.objects.filter(pneu=pneu).order_by("-pk").first()
        if dernier and date < dernier.date:
            raise ValidationError("La date de dépose ne peut précéder le dernier mouvement.")
        if kilometrage is None or int(kilometrage) < pneu.kilometrage_pose:
            raise ValidationError(f"Le compteur doit être au moins égal à {pneu.kilometrage_pose} km.")
        if date < pneu.date_pose:
            raise ValidationError("La date de dépose ne peut précéder la pose.")
        vehicule = Vehicule.objects.select_for_update().get(pk=pneu.vehicule_id)
        position = pneu.position
        pneu.kilometrage_cumule += int(kilometrage) - pneu.kilometrage_pose
        pneu.statut, pneu.vehicule, pneu.position = self.USAGE, None, ""
        pneu.date_pose, pneu.kilometrage_pose = None, None
        pneu.save(update_fields=[
            "kilometrage_cumule", "statut", "vehicule", "position", "date_pose", "kilometrage_pose",
        ])
        MouvementPneu.objects.create(
            pneu=pneu, type=MouvementPneu.DEPOSE, date=date, kilometrage=int(kilometrage),
            vehicule=vehicule, position=position, motif=motif, cree_par=utilisateur,
        )
        self.refresh_from_db()
        return self

    @transaction.atomic
    def enregistrer_controle_usure(self, date=None, kilometrage=None, profondeur_mm=None, motif="", utilisateur=None):
        """Enregistre un relevé sur un pneu monté, sans créer de mouvement de stock ni d'écriture."""
        from apps.transport.models import Vehicule
        from .models_magasin import ArticleMagasin

        self._verifier_local()
        if self.pk is None:
            raise ValidationError("Enregistrez le pneu avant son contrôle.")
        date = date or timezone.localdate()
        try:
            profondeur = Decimal(str(profondeur_mm)).quantize(Decimal("0.1"))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError("Indiquez une profondeur de sculpture comprise entre 0 et 99,9 mm.")
        if not profondeur.is_finite() or profondeur < Decimal("0.0") or profondeur > Decimal("99.9"):
            raise ValidationError("La profondeur doit être comprise entre 0 et 99,9 mm.")

        # Même ordre que monter() : article magasin, pneu, puis véhicule.
        ArticleMagasin.objects.select_for_update().get(pk=self.article_id)
        pneu = Pneu.objects.select_for_update().get(pk=self.pk)
        pneu._verifier_local()
        if pneu.statut != self.MONTE or not pneu.vehicule_id:
            raise ValidationError("Le contrôle d'usure exige un pneu actuellement monté.")
        if date < pneu.date_pose:
            raise ValidationError("La date du contrôle ne peut précéder la pose actuelle.")
        if kilometrage is None or int(kilometrage) < pneu.kilometrage_pose:
            raise ValidationError(
                f"Le compteur doit être au moins égal au kilométrage de pose ({pneu.kilometrage_pose} km)."
            )
        vehicule = Vehicule.objects.select_for_update().get(pk=pneu.vehicule_id)
        dernier = ControleUsurePneu.objects.filter(pneu=pneu).order_by("-date", "-pk").first()
        if dernier and date < dernier.date:
            raise ValidationError("La date du contrôle ne peut précéder le dernier relevé d'usure.")
        dernier_vehicule = ControleUsurePneu.objects.filter(
            pneu=pneu, vehicule=vehicule,
        ).order_by("-date", "-pk").first()
        if dernier_vehicule and int(kilometrage) < dernier_vehicule.kilometrage:
            raise ValidationError(
                f"Le compteur est inférieur au dernier contrôle de ce véhicule ({dernier_vehicule.kilometrage} km)."
            )
        dernier_mouvement = MouvementPneu.objects.filter(
            pneu=pneu, vehicule=vehicule, kilometrage__isnull=False,
        ).order_by("-date", "-pk").first()
        if dernier_mouvement and int(kilometrage) < dernier_mouvement.kilometrage:
            raise ValidationError(
                f"Le compteur est inférieur au dernier mouvement de ce véhicule ({dernier_mouvement.kilometrage} km)."
            )
        controle = ControleUsurePneu.objects.create(
            pneu=pneu, date=date, kilometrage=int(kilometrage), profondeur_mm=profondeur,
            seuil_applique_mm=pneu.seuil_remplacement_mm, vehicule=vehicule, position=pneu.position,
            motif=motif, cree_par=utilisateur,
        )
        self.refresh_from_db()
        return controle

    @transaction.atomic
    def reformer(self, date=None, kilometrage=None, motif="", utilisateur=None):
        """Réforme un pneu ; un pneu neuf est d'abord sorti du stock et passé en charge."""
        from apps.transport.models import Vehicule
        from .models_magasin import ArticleMagasin, sortir

        self._verifier_local()
        if self.pk is None:
            raise ValidationError("Enregistrez le pneu avant sa réforme.")
        date = date or timezone.localdate()
        article = ArticleMagasin.objects.select_for_update().get(pk=self.article_id)
        pneu = Pneu.objects.select_for_update().get(pk=self.pk)
        pneu._verifier_local()
        if article.categorie != ArticleMagasin.PNEU:
            raise ValidationError("L'article associé n'est plus de catégorie Pneu.")
        if pneu.statut == self.REFORME:
            raise ValidationError("Ce pneu est déjà réformé.")
        dernier = MouvementPneu.objects.filter(pneu=pneu).order_by("-pk").first()
        if dernier and date < dernier.date:
            raise ValidationError("La date de réforme ne peut précéder le dernier mouvement.")
        mouvement_magasin = None
        vehicule_historique, position_historique = None, ""
        if pneu.statut == self.STOCK:
            if pneu.comptabilise:
                raise ValidationError("Ce pneu en stock est déjà comptabilisé ; vérifiez son historique.")
            pneu.comptabilise = True
            pneu.save(update_fields=["comptabilise"])
            mouvement_magasin = sortir(
                article, 1, None, motif or f"Réforme pneu {pneu.numero}",
                date=date, utilisateur=utilisateur,
            )
        elif pneu.statut == self.MONTE:
            if kilometrage is None or int(kilometrage) < pneu.kilometrage_pose:
                raise ValidationError(f"Le compteur doit être au moins égal à {pneu.kilometrage_pose} km.")
            if date < pneu.date_pose:
                raise ValidationError("La date de réforme ne peut précéder la pose.")
            vehicule_historique = Vehicule.objects.select_for_update().get(pk=pneu.vehicule_id)
            position_historique = pneu.position
            pneu.kilometrage_cumule += int(kilometrage) - pneu.kilometrage_pose
            MouvementPneu.objects.create(
                pneu=pneu, type=MouvementPneu.DEPOSE, date=date, kilometrage=int(kilometrage),
                vehicule=vehicule_historique, position=position_historique,
                motif=motif or "Dépose avant réforme", cree_par=utilisateur,
            )
        elif pneu.statut != self.USAGE:
            raise ValidationError("État du pneu incompatible avec une réforme.")
        pneu.statut, pneu.vehicule, pneu.position = self.REFORME, None, ""
        pneu.date_pose, pneu.kilometrage_pose = None, None
        pneu.save(update_fields=[
            "statut", "vehicule", "position", "date_pose", "kilometrage_pose", "kilometrage_cumule", "comptabilise",
        ])
        MouvementPneu.objects.create(
            pneu=pneu, type=MouvementPneu.REFORME, date=date,
            kilometrage=int(kilometrage) if kilometrage is not None else None,
            vehicule=vehicule_historique, position=position_historique, motif=motif,
            ecriture=mouvement_magasin.ecriture if mouvement_magasin else None, cree_par=utilisateur,
        )
        self.refresh_from_db()
        return self


class MouvementPneu(models.Model):
    objects = HistoriquePneuManager()

    RECEPTION, POSE, DEPOSE, REFORME = "RECEPTION", "POSE", "DEPOSE", "REFORME"
    TYPES = [(RECEPTION, "Entrée en stock"), (POSE, "Montage"), (DEPOSE, "Démontage"), (REFORME, "Réforme")]

    uid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    pneu = models.ForeignKey(Pneu, on_delete=models.PROTECT, related_name="mouvements")
    type = models.CharField(max_length=12, choices=TYPES)
    date = models.DateField()
    kilometrage = models.PositiveBigIntegerField(null=True, blank=True)
    position = models.CharField(max_length=12, choices=POSITIONS, blank=True)
    motif = models.CharField(max_length=150, blank=True)
    vehicule = models.ForeignKey(
        "transport.Vehicule", null=True, blank=True, on_delete=models.PROTECT, related_name="mouvements_pneus",
    )
    ecriture = models.ForeignKey(
        "comptabilite.Ecriture", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "pk"]
        verbose_name = "Mouvement de pneu"
        verbose_name_plural = "Historique des pneus"

    def __str__(self):
        return f"{self.get_type_display()} · {self.pneu.numero} · {self.date:%d/%m/%Y}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("L'historique des pneus est immuable ; ajoutez un nouveau mouvement.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("L'historique des pneus est immuable.")


class ControleUsurePneu(models.Model):
    objects = HistoriquePneuManager()

    """Relevé d'usure immuable, avec photographie du véhicule, de la position et du seuil appliqué."""

    uid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    pneu = models.ForeignKey(Pneu, on_delete=models.PROTECT, related_name="controles_usure")
    date = models.DateField()
    kilometrage = models.PositiveBigIntegerField()
    profondeur_mm = models.DecimalField(
        "Profondeur restante (mm)", max_digits=4, decimal_places=1,
        validators=[MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("99.9"))],
    )
    seuil_applique_mm = models.DecimalField(
        "Seuil appliqué (mm)", max_digits=4, decimal_places=1,
        validators=[MinValueValidator(Decimal("0.0")), MaxValueValidator(Decimal("99.9"))],
    )
    vehicule = models.ForeignKey(
        "transport.Vehicule", on_delete=models.PROTECT, related_name="controles_usure_pneus",
    )
    position = models.CharField(max_length=12, choices=POSITIONS)
    motif = models.CharField(max_length=150, blank=True)
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-pk"]
        verbose_name = "Contrôle d'usure de pneu"
        verbose_name_plural = "Contrôles d'usure des pneus"
        indexes = [models.Index(fields=["pneu", "date"], name="gar_usure_pneu_date_idx")]

    @property
    def alerte_remplacement(self):
        return self.profondeur_mm <= self.seuil_applique_mm

    def __str__(self):
        return f"{self.pneu.numero} · {self.profondeur_mm} mm · {self.date:%d/%m/%Y}"

    def clean(self):
        if self.profondeur_mm is None or not Decimal("0.0") <= self.profondeur_mm <= Decimal("99.9"):
            raise ValidationError("La profondeur doit être comprise entre 0 et 99,9 mm.")
        if self.seuil_applique_mm is None or not Decimal("0.0") <= self.seuil_applique_mm <= Decimal("99.9"):
            raise ValidationError("Le seuil appliqué doit être compris entre 0 et 99,9 mm.")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Les contrôles d'usure sont immuables ; ajoutez un nouveau relevé.")
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Les contrôles d'usure sont immuables.")

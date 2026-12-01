"""Inventaire physique du parc immobilisé.

Les observations sont un constat extra-comptable : elles ne modifient jamais
la fiche d'immobilisation et ne génèrent aucune écriture automatique.
"""
import uuid
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Prefetch, Q
from django.utils import timezone

from apps.core.models import Sequence

from .validation import relire_piece

ZERO = Decimal("0")


class InventairePhysiqueImmobilisation(models.Model):
    BROUILLON, VALIDE = "BROUILLON", "VALIDE"
    STATUTS = [(BROUILLON, "En cours"), (VALIDE, "Clôturé")]

    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    reference = models.CharField(max_length=30, unique=True, blank=True)
    date_inventaire = models.DateField()
    intitule = models.CharField(max_length=120)
    statut = models.CharField(max_length=10, choices=STATUTS, default=BROUILLON)
    commentaire = models.TextField(blank=True)
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    cree_le = models.DateTimeField(auto_now_add=True)
    valide_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    valide_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date_inventaire", "-pk"]
        verbose_name = "Inventaire physique des immobilisations"
        verbose_name_plural = "Inventaires physiques des immobilisations"

    def __str__(self):
        return f"{self.reference} — {self.intitule}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = Sequence.piece("INVIMM", self.date_inventaire.year)
        super().save(*args, **kwargs)

    @property
    def nombre_lignes(self):
        return len(self.lignes.all()) + len(self.biens_non_references.all())

    @property
    def nombre_comptees(self):
        return (
            sum(1 for ligne in self.lignes.all() if ligne.present is not None)
            + len(self.biens_non_references.all())
        )

    @property
    def nombre_absentes(self):
        return sum(1 for ligne in self.lignes.all() if ligne.present is False)

    @property
    def nombre_anomalies(self):
        anomalies = sum(
            1 for ligne in self.lignes.all()
            if ligne.ecarts and ligne.ecarts != ["NON_COMPTE"]
        )
        return anomalies + len(self.biens_non_references.all())


class LigneInventairePhysiqueImmobilisation(models.Model):
    CONFORME, A_REPARER, HORS_SERVICE, A_VERIFIER = (
        "CONFORME", "A_REPARER", "HORS_SERVICE", "A_VERIFIER",
    )
    ETATS = [
        (CONFORME, "Conforme"),
        (A_REPARER, "À réparer"),
        (HORS_SERVICE, "Hors service"),
        (A_VERIFIER, "À vérifier"),
    ]

    inventaire = models.ForeignKey(
        InventairePhysiqueImmobilisation, on_delete=models.CASCADE, related_name="lignes",
    )
    immobilisation = models.ForeignKey(
        "garage.Immobilisation", on_delete=models.PROTECT, related_name="lignes_inventaire_physique",
    )
    numero = models.CharField(max_length=30)
    designation = models.CharField(max_length=150)
    reference_serie = models.CharField(max_length=100, blank=True)
    emplacement = models.CharField(max_length=100, blank=True)
    vehicule_immatriculation = models.CharField(max_length=30, blank=True)
    valeur_origine = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    amortissements_cumules = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    depreciations_cumulees = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)
    valeur_nette_comptable = models.DecimalField(max_digits=14, decimal_places=0, default=ZERO)

    present = models.BooleanField(null=True, blank=True)
    etat = models.CharField(max_length=14, choices=ETATS, blank=True)
    reference_serie_constatee = models.CharField(max_length=100, blank=True)
    emplacement_constate = models.CharField(max_length=100, blank=True)
    vehicule_immatriculation_constatee = models.CharField(max_length=30, blank=True)
    commentaire = models.CharField(max_length=250, blank=True)
    observe_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    observe_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["numero", "pk"]
        verbose_name = "Ligne d'inventaire physique"
        verbose_name_plural = "Lignes d'inventaire physique"
        constraints = [
            models.UniqueConstraint(
                fields=["inventaire", "immobilisation"],
                name="garage_inv_phys_asset_uq",
            ),
        ]
        indexes = [
            models.Index(fields=["inventaire", "present"], name="gar_inv_phys_stat_idx"),
        ]

    def __str__(self):
        return f"{self.numero} — {self.designation}"

    @staticmethod
    def _normaliser(valeur):
        return (valeur or "").strip().casefold()

    @property
    def ecarts(self):
        if self.present is None:
            return ["NON_COMPTE"]
        if self.present is False:
            return ["ABSENT"]
        ecarts = []
        if self._normaliser(self.reference_serie) != self._normaliser(self.reference_serie_constatee):
            ecarts.append("SERIE")
        if self._normaliser(self.emplacement) != self._normaliser(self.emplacement_constate):
            ecarts.append("EMPLACEMENT")
        if self._normaliser(self.vehicule_immatriculation) != self._normaliser(
            self.vehicule_immatriculation_constatee
        ):
            ecarts.append("VEHICULE")
        if self.etat != self.CONFORME:
            ecarts.append("ETAT")
        return ecarts

    @property
    def conforme(self):
        return self.present is True and not self.ecarts

    def clean(self):
        erreurs = {}
        if self.present is True and self.etat not in dict(self.ETATS):
            erreurs["etat"] = "Choisissez l'état physique constaté."
        if self.present is False and not self.commentaire.strip():
            erreurs["commentaire"] = "Expliquez pourquoi le bien est déclaré absent."
        if self.present is None and (self.etat or self.commentaire or self.reference_serie_constatee
                                     or self.emplacement_constate or self.vehicule_immatriculation_constatee):
            erreurs["present"] = "Indiquez d'abord si le bien a été retrouvé."
        if erreurs:
            raise ValidationError(erreurs)


class BienNonReferenceInventorie(models.Model):
    """Bien découvert sur le terrain sans fiche comptable correspondante.

    Ce constat reste extra-comptable : il ne crée ni immobilisation, ni écriture.
    """
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    inventaire = models.ForeignKey(
        InventairePhysiqueImmobilisation,
        on_delete=models.CASCADE,
        related_name="biens_non_references",
    )
    reference_constatee = models.CharField(max_length=50, blank=True)
    designation = models.CharField(max_length=150)
    reference_serie_constatee = models.CharField(max_length=100, blank=True)
    emplacement_constate = models.CharField(max_length=100, blank=True)
    vehicule_immatriculation_constatee = models.CharField(max_length=30, blank=True)
    etat = models.CharField(
        max_length=14, choices=LigneInventairePhysiqueImmobilisation.ETATS,
        default=LigneInventairePhysiqueImmobilisation.CONFORME,
    )
    valeur_estimee = models.DecimalField(
        max_digits=14, decimal_places=0, null=True, blank=True,
        help_text="Estimation de terrain non comptabilisée, à faire valider séparément.",
    )
    commentaire = models.CharField(max_length=250, blank=True)
    observe_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    observe_le = models.DateTimeField(default=timezone.now)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["designation", "pk"]
        verbose_name = "Bien trouvé sans fiche d'immobilisation"
        verbose_name_plural = "Biens trouvés sans fiche d'immobilisation"

    def __str__(self):
        return self.reference_constatee or self.designation

    def clean(self):
        erreurs = {}
        if not self.designation or not self.designation.strip():
            erreurs["designation"] = "Décrivez le bien trouvé."
        if self.etat not in dict(LigneInventairePhysiqueImmobilisation.ETATS):
            erreurs["etat"] = "Choisissez l'état physique constaté."
        elif self.etat != LigneInventairePhysiqueImmobilisation.CONFORME and not self.commentaire.strip():
            erreurs["commentaire"] = "Commentez un bien à réparer, hors service ou à vérifier."
        if self.valeur_estimee is not None:
            try:
                estimation = Decimal(str(self.valeur_estimee))
            except (InvalidOperation, TypeError, ValueError):
                erreurs["valeur_estimee"] = "L'estimation doit être un montant numérique."
            else:
                if not estimation.is_finite() or estimation < ZERO:
                    erreurs["valeur_estimee"] = "L'estimation doit être un montant fini et positif ou nul."
        if erreurs:
            raise ValidationError(erreurs)


@transaction.atomic
def ouvrir_inventaire_physique(date_inventaire, intitule, utilisateur=None):
    """Fige le registre des biens existant à la date choisie, sans écriture comptable."""
    from apps.core.synchronisation import verifier_saisie
    from .models_magasin import (
        AjustementDepreciationImmobilisation, DotationAmortissement, Immobilisation,
    )

    verifier_saisie("la saisie du garage")
    if date_inventaire is None or date_inventaire > timezone.localdate():
        raise ValidationError("La date d'inventaire ne peut pas être future.")
    intitule = (intitule or "").strip()
    if not intitule:
        raise ValidationError("Indiquez l'intitulé de l'inventaire.")

    inventaire = InventairePhysiqueImmobilisation(
        date_inventaire=date_inventaire, intitule=intitule, cree_par=utilisateur,
    )
    inventaire.full_clean(exclude=["reference"])
    inventaire.save()

    fiches = (
        Immobilisation.objects.filter(date_acquisition__lte=date_inventaire)
        .filter(
            Q(sortie__isnull=True)
            | Q(sortie__ecriture_sortie__isnull=True)
            | Q(sortie__date_sortie__gt=date_inventaire)
        )
        .select_related("vehicule")
        .prefetch_related(
            Prefetch(
                "dotations",
                queryset=DotationAmortissement.objects.filter(
                    date_fin__lte=date_inventaire,
                ).order_by("date_debut", "pk"),
                to_attr="_dotations_inventaire",
            ),
            Prefetch(
                "ajustements_depreciation",
                queryset=AjustementDepreciationImmobilisation.objects.filter(
                    date_evaluation__lte=date_inventaire,
                ).order_by("date_evaluation", "pk"),
                to_attr="_ajustements_inventaire",
            ),
        )
        .order_by("numero", "pk")
    )
    lignes = []
    for fiche in fiches:
        dotations = fiche._dotations_inventaire
        ajustements = fiche._ajustements_inventaire
        amortissements = sum((dotation.montant for dotation in dotations), ZERO)
        depreciations = ajustements[-1].solde_apres if ajustements else ZERO
        valeur_nette = max(ZERO, fiche.valeur_origine - amortissements - depreciations)
        lignes.append(LigneInventairePhysiqueImmobilisation(
            inventaire=inventaire,
            immobilisation=fiche,
            numero=fiche.numero,
            designation=fiche.designation,
            reference_serie=fiche.reference_serie,
            emplacement=fiche.emplacement,
            vehicule_immatriculation=fiche.vehicule.immatriculation if fiche.vehicule_id else "",
            valeur_origine=fiche.valeur_origine,
            amortissements_cumules=amortissements,
            depreciations_cumulees=depreciations,
            valeur_nette_comptable=valeur_nette,
        ))
    # Une campagne peut aussi servir à recenser des biens trouvés sans fiche,
    # même si aucun actif du registre n'est attendu à cette date.
    if lignes:
        LigneInventairePhysiqueImmobilisation.objects.bulk_create(lignes, batch_size=500)
    return inventaire


@transaction.atomic
def enregistrer_bien_non_reference_inventorie(
    inventaire, designation, reference_constatee="", reference_serie_constatee="",
    emplacement_constate="", vehicule_immatriculation_constatee="",
    etat=LigneInventairePhysiqueImmobilisation.CONFORME, valeur_estimee=None,
    commentaire="", uid=None, utilisateur=None,
):
    """Ajoute de façon idempotente un bien trouvé sans fiche dans une campagne ouverte."""
    pk = getattr(inventaire, "pk", inventaire)
    if not isinstance(inventaire, InventairePhysiqueImmobilisation):
        inventaire = InventairePhysiqueImmobilisation.objects.get(pk=pk)
    relire_piece(inventaire, "Cet inventaire", requis=True)
    if inventaire.statut != InventairePhysiqueImmobilisation.BROUILLON:
        raise ValidationError("Cet inventaire est déjà clôturé ; ses constats sont immuables.")

    try:
        identifiant = uuid.UUID(str(uid)) if uid else uuid.uuid4()
    except (TypeError, ValueError, AttributeError):
        raise ValidationError("L'identifiant du constat est invalide.") from None

    if valeur_estimee in (None, ""):
        estimation = None
    else:
        try:
            estimation = Decimal(str(valeur_estimee).strip().replace(" ", "").replace(",", "."))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError("L'estimation doit être un montant numérique.") from None
        if not estimation.is_finite():
            raise ValidationError("L'estimation doit être un montant fini.")

    valeurs = {
        "reference_constatee": (reference_constatee or "").strip(),
        "designation": (designation or "").strip(),
        "reference_serie_constatee": (reference_serie_constatee or "").strip(),
        "emplacement_constate": (emplacement_constate or "").strip(),
        "vehicule_immatriculation_constatee": (vehicule_immatriculation_constatee or "").strip(),
        "etat": etat,
        "valeur_estimee": estimation,
        "commentaire": (commentaire or "").strip(),
    }

    existant = BienNonReferenceInventorie.objects.filter(uid=identifiant).first()
    if existant is not None:
        relire_piece(existant, "Ce constat", requis=True)
        if (
            existant.inventaire_id == inventaire.pk
            and all(getattr(existant, champ) == valeur for champ, valeur in valeurs.items())
        ):
            return existant
        raise ValidationError("Cet identifiant de constat est déjà utilisé pour un autre contenu.")

    bien = BienNonReferenceInventorie(
        uid=identifiant,
        inventaire=inventaire,
        observe_par=utilisateur,
        observe_le=timezone.now(),
        **valeurs,
    )
    bien.full_clean()
    bien.save()
    return bien


@transaction.atomic
def enregistrer_observation_inventaire(
    ligne, present, etat="", reference_serie_constatee="", emplacement_constate="",
    vehicule_immatriculation_constatee="", commentaire="", utilisateur=None,
):
    """Enregistre le constat physique en conservant le snapshot comptable initial."""
    pk = getattr(ligne, "pk", ligne)
    ligne_modele = LigneInventairePhysiqueImmobilisation
    if pk is None:
        relire_piece(ligne, "Cette ligne d'inventaire", requis=True)
    if getattr(getattr(ligne, "_state", None), "db", None) not in (None, "default"):
        relire_piece(ligne, "Cette ligne d'inventaire", requis=True)

    # Toutes les opérations verrouillent d'abord la campagne, puis ses lignes.
    # La clôture suit déjà cet ordre ; le conserver ici évite un interblocage
    # observation (ligne -> campagne) contre clôture (campagne -> lignes).
    if not isinstance(ligne, ligne_modele):
        ligne = ligne_modele.objects.only("inventaire_id").get(pk=pk)
    inventaire = InventairePhysiqueImmobilisation.objects.get(pk=ligne.inventaire_id)
    relire_piece(inventaire, "Cet inventaire", requis=True)
    if inventaire.statut != InventairePhysiqueImmobilisation.BROUILLON:
        raise ValidationError("Cet inventaire est déjà clôturé ; ses observations sont immuables.")

    # Relire la ligne après le verrou parent : on ne conserve aucune valeur
    # d'observation potentiellement périmée fournie par l'écran.
    ligne = ligne_modele.objects.get(pk=pk, inventaire_id=inventaire.pk)
    relire_piece(ligne, "Cette ligne d'inventaire", requis=True)
    if ligne.inventaire_id != inventaire.pk:
        raise ValidationError("Cette ligne ne fait plus partie de cet inventaire.")
    courante = ligne
    if present not in (True, False):
        raise ValidationError("Indiquez si le bien a été retrouvé.")
    commentaire = (commentaire or "").strip()
    if present:
        if etat not in dict(ligne_modele.ETATS):
            raise ValidationError("Choisissez l'état physique constaté.")
        if etat != ligne_modele.CONFORME and not commentaire:
            raise ValidationError("Commentez un bien à réparer, hors service ou à vérifier.")
        courante.etat = etat
        courante.reference_serie_constatee = (reference_serie_constatee or "").strip()
        courante.emplacement_constate = (emplacement_constate or "").strip()
        courante.vehicule_immatriculation_constatee = (vehicule_immatriculation_constatee or "").strip()
    else:
        if not commentaire:
            raise ValidationError("Expliquez pourquoi le bien est déclaré absent.")
        courante.etat = ""
        courante.reference_serie_constatee = ""
        courante.emplacement_constate = ""
        courante.vehicule_immatriculation_constatee = ""
    courante.present = present
    courante.commentaire = commentaire
    courante.observe_par = utilisateur
    courante.observe_le = timezone.now()
    courante.full_clean()
    courante.save(update_fields=[
        "present", "etat", "reference_serie_constatee", "emplacement_constate",
        "vehicule_immatriculation_constatee", "commentaire", "observe_par", "observe_le",
    ])
    return courante


@transaction.atomic
def cloturer_inventaire_physique(inventaire, utilisateur=None):
    """Clôture l'inventaire après observation de chaque bien ; aucun ajustement automatique."""
    pk = getattr(inventaire, "pk", inventaire)
    if getattr(getattr(inventaire, "_state", None), "db", None) not in (None, "default"):
        relire_piece(inventaire, "Cet inventaire", requis=True)
    if not isinstance(inventaire, InventairePhysiqueImmobilisation):
        inventaire = InventairePhysiqueImmobilisation.objects.get(pk=pk)
    relire_piece(inventaire, "Cet inventaire", requis=True)
    campagne = inventaire
    if campagne.statut != InventairePhysiqueImmobilisation.BROUILLON:
        raise ValidationError("Cet inventaire est déjà clôturé.")
    lignes = list(
        LigneInventairePhysiqueImmobilisation.objects
        .select_for_update().filter(inventaire=campagne).order_by("pk")
    )
    biens_non_references = list(
        BienNonReferenceInventorie.objects.select_for_update()
        .filter(inventaire=campagne).order_by("pk")
    )
    if not lignes and not biens_non_references:
        raise ValidationError("Un inventaire vide ne peut pas être clôturé.")
    incompletes = [
        ligne.numero for ligne in lignes
        if ligne.present is None
        or (ligne.present is True and ligne.etat not in dict(LigneInventairePhysiqueImmobilisation.ETATS))
        or (ligne.present is False and not ligne.commentaire.strip())
    ]
    if incompletes:
        exemples = ", ".join(incompletes[:5])
        raise ValidationError(f"Observation manquante ou incomplète pour : {exemples}.")
    campagne.statut = InventairePhysiqueImmobilisation.VALIDE
    campagne.valide_par = utilisateur
    campagne.valide_le = timezone.now()
    campagne.save(update_fields=["statut", "valide_par", "valide_le"])
    return campagne

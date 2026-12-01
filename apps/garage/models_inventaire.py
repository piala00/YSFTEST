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
        return len(self.lignes.all())

    @property
    def nombre_comptees(self):
        return sum(1 for ligne in self.lignes.all() if ligne.present is not None)

    @property
    def nombre_absentes(self):
        return sum(1 for ligne in self.lignes.all() if ligne.present is False)

    @property
    def nombre_biens_decouverts(self):
        # Utiliser la collection préchargée lorsque la liste d'inventaires
        # fait un prefetch_related("biens_decouverts"). Un filter().count()
        # contourne le cache Django et déclenche une requête par campagne.
        return sum(1 for bien in self.biens_decouverts.all() if bien.annule_le is None)

    @property
    def nombre_anomalies(self):
        biens_actifs = sum(1 for bien in self.biens_decouverts.all() if bien.annule_le is None)
        return (
            sum(1 for ligne in self.lignes.all() if ligne.ecarts and ligne.ecarts != ["NON_COMPTE"])
            + biens_actifs
        )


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




class BienDecouvertInventairePhysique(models.Model):
    """Bien matériel trouvé pendant le comptage mais absent du registre des immobilisations.

    Cette fiche de constat ne crée ni immobilisation, ni écriture, ni ajustement comptable.
    """
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    reference = models.CharField(max_length=30, unique=True, blank=True)
    inventaire = models.ForeignKey(
        InventairePhysiqueImmobilisation, on_delete=models.CASCADE,
        related_name="biens_decouverts",
    )
    designation = models.CharField(max_length=150)
    quantite = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("1"))
    unite = models.CharField(max_length=20, default="unité")
    reference_serie = models.CharField(max_length=100, blank=True)
    emplacement = models.CharField(max_length=100, blank=True)
    vehicule_immatriculation = models.CharField(max_length=30, blank=True)
    etat = models.CharField(
        max_length=14, choices=LigneInventairePhysiqueImmobilisation.ETATS,
    )
    commentaire = models.CharField(max_length=250, blank=True)
    observe_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    observe_le = models.DateTimeField(auto_now_add=True)
    modifie_le = models.DateTimeField(null=True, blank=True)
    modifie_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    annule_le = models.DateTimeField(null=True, blank=True)
    annule_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    motif_annulation = models.CharField(max_length=250, blank=True)

    class Meta:
        ordering = ["reference", "pk"]
        verbose_name = "Bien découvert sans fiche d'immobilisation"
        verbose_name_plural = "Biens découverts sans fiche d'immobilisation"
        indexes = [
            models.Index(fields=["inventaire", "reference"], name="gar_inv_dec_ref_idx"),
        ]

    def __str__(self):
        return f"{self.reference} — {self.designation}"

    @property
    def actif(self):
        return self.annule_le is None

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = Sequence.piece("INVD", self.inventaire.date_inventaire.year)
        super().save(*args, **kwargs)

    def clean(self):
        erreurs = {}
        if not self.designation or not self.designation.strip():
            erreurs["designation"] = "Décrivez le bien découvert."
        if not self.unite or not self.unite.strip():
            erreurs["unite"] = "Indiquez l'unité de comptage."
        if self.quantite is None or not self.quantite.is_finite() or self.quantite <= ZERO:
            erreurs["quantite"] = "La quantité doit être strictement positive."
        if self.etat not in dict(LigneInventairePhysiqueImmobilisation.ETATS):
            erreurs["etat"] = "Choisissez l'état physique constaté."
        elif self.etat != LigneInventairePhysiqueImmobilisation.CONFORME and not self.commentaire.strip():
            erreurs["commentaire"] = "Commentez un bien découvert à réparer, hors service ou à vérifier."
        if self.annule_le and not self.motif_annulation.strip():
            erreurs["motif_annulation"] = "Indiquez le motif de l'annulation du constat."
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
    if lignes:
        LigneInventairePhysiqueImmobilisation.objects.bulk_create(lignes, batch_size=500)
    return inventaire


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
def enregistrer_bien_decouvert_inventaire(
    inventaire, designation, quantite="1", unite="unité", reference_serie="",
    emplacement="", vehicule_immatriculation="", etat="", commentaire="", utilisateur=None,
):
    """Consigne un bien trouvé hors registre, sans créer d'actif ni d'écriture."""
    pk = getattr(inventaire, "pk", inventaire)
    if getattr(getattr(inventaire, "_state", None), "db", None) not in (None, "default"):
        relire_piece(inventaire, "Cet inventaire", requis=True)
    if not isinstance(inventaire, InventairePhysiqueImmobilisation):
        inventaire = InventairePhysiqueImmobilisation.objects.get(pk=pk)
    relire_piece(inventaire, "Cet inventaire", requis=True)
    if inventaire.statut != InventairePhysiqueImmobilisation.BROUILLON:
        raise ValidationError("Cet inventaire est déjà clôturé ; aucun bien ne peut y être ajouté.")

    try:
        quantite = Decimal(str(quantite))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Saisissez une quantité numérique valide.") from None
    if not quantite.is_finite() or quantite <= ZERO:
        raise ValidationError("La quantité doit être strictement positive.")

    bien = BienDecouvertInventairePhysique(
        inventaire=inventaire,
        designation=(designation or "").strip(),
        quantite=quantite,
        unite=(unite or "").strip(),
        reference_serie=(reference_serie or "").strip(),
        emplacement=(emplacement or "").strip(),
        vehicule_immatriculation=(vehicule_immatriculation or "").strip(),
        etat=(etat or "").strip(),
        commentaire=(commentaire or "").strip(),
        observe_par=utilisateur,
    )
    bien.full_clean(exclude=["reference"])
    bien.save()
    return bien



@transaction.atomic
def modifier_bien_decouvert_inventaire(
    bien, designation, quantite="1", unite="unité", reference_serie="",
    emplacement="", vehicule_immatriculation="", etat="", commentaire="",
    utilisateur=None,
):
    """Corrige un constat avant clôture en conservant UID, référence et trace initiale."""
    pk = getattr(bien, "pk", bien)
    if getattr(getattr(bien, "_state", None), "db", None) not in (None, "default"):
        relire_piece(bien, "Ce constat", requis=True)
    if isinstance(bien, BienDecouvertInventairePhysique):
        inventaire_id = bien.inventaire_id
    else:
        inventaire_id = BienDecouvertInventairePhysique.objects.values_list(
            "inventaire_id", flat=True,
        ).get(pk=pk)

    inventaire = InventairePhysiqueImmobilisation.objects.get(pk=inventaire_id)
    relire_piece(inventaire, "Cet inventaire", requis=True)
    if inventaire.statut != InventairePhysiqueImmobilisation.BROUILLON:
        raise ValidationError("Cet inventaire est déjà clôturé ; ses constats sont immuables.")

    courant = BienDecouvertInventairePhysique.objects.get(pk=pk, inventaire_id=inventaire.pk)
    relire_piece(courant, "Ce constat", requis=True)
    if courant.annule_le is not None:
        raise ValidationError("Ce constat est déjà annulé et ne peut plus être corrigé.")

    try:
        quantite = Decimal(str(quantite).strip().replace(" ", "").replace(",", "."))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Saisissez une quantité numérique valide.") from None
    if not quantite.is_finite() or quantite <= ZERO:
        raise ValidationError("La quantité doit être strictement positive.")

    courant.designation = (designation or "").strip()
    courant.quantite = quantite
    courant.unite = (unite or "").strip()
    courant.reference_serie = (reference_serie or "").strip()
    courant.emplacement = (emplacement or "").strip()
    courant.vehicule_immatriculation = (vehicule_immatriculation or "").strip()
    courant.etat = (etat or "").strip()
    courant.commentaire = (commentaire or "").strip()
    courant.modifie_par = utilisateur
    courant.modifie_le = timezone.now()
    courant.full_clean()
    courant.save(update_fields=[
        "designation", "quantite", "unite", "reference_serie", "emplacement",
        "vehicule_immatriculation", "etat", "commentaire", "modifie_par", "modifie_le",
    ])
    return courant


@transaction.atomic
def annuler_bien_decouvert_inventaire(bien, motif, utilisateur=None):
    """Annule sans effacer le constat, uniquement tant que la campagne reste ouverte."""
    pk = getattr(bien, "pk", bien)
    if getattr(getattr(bien, "_state", None), "db", None) not in (None, "default"):
        relire_piece(bien, "Ce constat", requis=True)
    if isinstance(bien, BienDecouvertInventairePhysique):
        inventaire_id = bien.inventaire_id
    else:
        inventaire_id = BienDecouvertInventairePhysique.objects.values_list(
            "inventaire_id", flat=True,
        ).get(pk=pk)

    inventaire = InventairePhysiqueImmobilisation.objects.get(pk=inventaire_id)
    relire_piece(inventaire, "Cet inventaire", requis=True)
    if inventaire.statut != InventairePhysiqueImmobilisation.BROUILLON:
        raise ValidationError("Cet inventaire est déjà clôturé ; ses constats sont immuables.")

    courant = BienDecouvertInventairePhysique.objects.get(pk=pk, inventaire_id=inventaire.pk)
    relire_piece(courant, "Ce constat", requis=True)
    if courant.annule_le is not None:
        raise ValidationError("Ce constat est déjà annulé.")
    motif = (motif or "").strip()
    if not motif:
        raise ValidationError("Indiquez le motif de l'annulation du constat.")
    if len(motif) > 250:
        raise ValidationError("Le motif d'annulation ne doit pas dépasser 250 caractères.")

    courant.annule_le = timezone.now()
    courant.annule_par = utilisateur
    courant.motif_annulation = motif
    courant.full_clean()
    courant.save(update_fields=["annule_le", "annule_par", "motif_annulation"])
    return courant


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
    tous_les_biens_decouverts = list(
        BienDecouvertInventairePhysique.objects
        .select_for_update().filter(inventaire=campagne).order_by("pk")
    )
    # Verrouiller aussi les constats annulés : une modification concurrente ne
    # doit jamais traverser la clôture de la campagne.
    biens_decouverts = [bien for bien in tous_les_biens_decouverts if bien.annule_le is None]
    if not lignes and not biens_decouverts:
        raise ValidationError("Un inventaire vide ne peut pas être clôturé.")
    for bien in biens_decouverts:
        bien.full_clean()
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

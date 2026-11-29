import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Sum

ZERO = Decimal("0")

CLASSES_SYSCOHADA = {
    1: "Comptes de ressources durables",
    2: "Comptes d'actif immobilisé",
    3: "Comptes de stocks",
    4: "Comptes de tiers",
    5: "Comptes de trésorerie",
    6: "Comptes de charges des activités ordinaires",
    7: "Comptes de produits des activités ordinaires",
    8: "Comptes des autres charges et des autres produits",
    9: "Comptes des engagements hors bilan et comptabilité analytique",
}


def longueur_comptes():
    """Longueur fixée des numéros de compte du dossier (0 : libre)."""
    from apps.core.models import Societe

    return Societe.objects.values_list("longueur_comptes", flat=True).first() or 0


def normaliser_numero(numero, longueur=None):
    """Numéro complété par des zéros à droite jusqu'à la longueur du dossier (« 4111 » → « 4111000 » à 7 chiffres).

    Les zéros à droite ne changent pas les regroupements par préfixe (classe 4, compte 41, 411…) : les états et
    les contrôles qui cherchent « commence par 411 » restent justes. Un numéro plus long est laissé tel quel.
    """
    if not isinstance(numero, str):
        return numero
    numero = numero.strip()
    longueur = longueur_comptes() if longueur is None else longueur
    if longueur and numero.isdigit() and len(numero) < longueur:
        return numero.ljust(longueur, "0")
    return numero


class CompteQuerySet(models.QuerySet):
    """Recherche par numéro exact normalisée : Compte.objects.get(numero="467") trouve 4670000 à 7 chiffres."""

    champ_numero = "numero"

    def _normaliser(self, kwargs):
        c = self.champ_numero
        if not any(k in kwargs for k in (c, f"{c}__exact", f"{c}__in")):
            return kwargs
        longueur = longueur_comptes()
        kwargs = dict(kwargs)
        for cle in (c, f"{c}__exact"):
            if cle in kwargs:
                kwargs[cle] = normaliser_numero(kwargs[cle], longueur)
        if f"{c}__in" in kwargs and not isinstance(kwargs[f"{c}__in"], models.QuerySet):
            kwargs[f"{c}__in"] = [normaliser_numero(n, longueur) for n in kwargs[f"{c}__in"]]
        return kwargs

    def filter(self, *args, **kwargs):
        return super().filter(*args, **self._normaliser(kwargs))

    def exclude(self, *args, **kwargs):
        return super().exclude(*args, **self._normaliser(kwargs))


class Compte(models.Model):
    numero = models.CharField("N° de compte", max_length=20, unique=True)
    intitule = models.CharField(max_length=200)
    lettrable = models.BooleanField(default=False, help_text="Comptes de tiers pouvant être lettrés")
    actif = models.BooleanField(default=True)

    objects = CompteQuerySet.as_manager()

    class Meta:
        ordering = ["numero"]
        verbose_name = "Compte"
        verbose_name_plural = "Plan comptable"

    def __str__(self):
        return f"{self.numero} - {self.intitule}"

    @property
    def classe(self):
        return int(self.numero[0]) if self.numero and self.numero[0].isdigit() else None

    @property
    def libelle_classe(self):
        return CLASSES_SYSCOHADA.get(self.classe, "")

    def save(self, *args, **kwargs):
        longueur = longueur_comptes()
        numero = str(self.numero or "").strip()
        if longueur and (not numero.isdigit() or len(numero) > longueur):
            raise ValidationError({"numero": f"Le compte doit être numérique et comporter au plus {longueur} chiffres."})
        self.numero = normaliser_numero(numero, longueur)
        super().save(*args, **kwargs)

    def clean(self):
        self.numero = (self.numero or "").strip()
        if not self.numero.isdigit():
            raise ValidationError({"numero": "Le numéro de compte ne doit contenir que des chiffres."})
        if self.numero[0] == "0":
            raise ValidationError({"numero": "Les classes SYSCOHADA vont de 1 à 9."})
        longueur = longueur_comptes()
        if longueur and len(self.numero) > longueur:
            raise ValidationError({"numero": f"Le plan comptable de la société est à {longueur} chiffres."})
        self.numero = normaliser_numero(self.numero, longueur)

    @classmethod
    def par_numero(cls, numero):
        try:
            return cls.objects.get(numero=numero)
        except cls.DoesNotExist:
            raise ValidationError(f"Le compte {numero} n'existe pas dans le plan comptable.")


class Journal(models.Model):
    TYPE_VENTE = "VENTE"
    TYPE_ACHAT = "ACHAT"
    TYPE_TRESORERIE = "TRESORERIE"
    TYPE_OD = "OD"
    TYPE_AN = "AN"
    TYPES = [
        (TYPE_VENTE, "Ventes"),
        (TYPE_ACHAT, "Achats"),
        (TYPE_TRESORERIE, "Trésorerie"),
        (TYPE_OD, "Opérations diverses"),
        (TYPE_AN, "À-nouveaux"),
    ]

    code = models.CharField(max_length=10, unique=True)
    intitule = models.CharField(max_length=100)
    type_journal = models.CharField("Type", max_length=15, choices=TYPES)
    compte_tresorerie = models.ForeignKey(
        Compte, null=True, blank=True, on_delete=models.PROTECT,
        help_text="Pour les journaux de trésorerie (banque, caisse)",
    )
    cloture_au = models.DateField(
        "Période clôturée jusqu'au", null=True, blank=True,
        help_text="Clôture des journaux : aucune écriture ne peut plus être passée ou validée à cette date ou avant",
    )

    class Meta:
        ordering = ["code"]
        verbose_name_plural = "Journaux"

    def __str__(self):
        return f"{self.code} - {self.intitule}"

    def verifier_periode(self, date):
        if self.cloture_au and date <= self.cloture_au:
            raise ValidationError(
                f"Le journal {self.code} est clôturé jusqu'au {self.cloture_au:%d/%m/%Y} : saisie impossible au {date:%d/%m/%Y}.")


class Taxe(models.Model):
    """Structure > Taux de taxes."""

    COLLECTEE = "COLLECTEE"
    DEDUCTIBLE = "DEDUCTIBLE"
    SENS = [(COLLECTEE, "Collectée (ventes)"), (DEDUCTIBLE, "Déductible (achats)")]

    code = models.CharField(max_length=10, unique=True)
    intitule = models.CharField(max_length=100)
    sens = models.CharField(max_length=12, choices=SENS)
    taux = models.DecimalField("Taux (%)", max_digits=5, decimal_places=2)
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, related_name="taxes")

    class Meta:
        ordering = ["code"]
        verbose_name = "Taux de taxe"
        verbose_name_plural = "Taux de taxes"

    def __str__(self):
        return f"{self.code} - {self.intitule} ({self.taux} %)"


class Banque(models.Model):
    """Structure > Banques : compte bancaire de la société, rattaché à un journal de trésorerie."""

    code = models.CharField(max_length=10, unique=True)
    intitule = models.CharField(max_length=100)
    domiciliation = models.CharField(max_length=100, blank=True)
    rib = models.CharField("RIB", max_length=40, blank=True)
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="banques",
                                limit_choices_to={"type_journal": "TRESORERIE"})

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} - {self.intitule}"

    @property
    def compte(self):
        return self.journal.compte_tresorerie


class SectionAnalytique(models.Model):
    """Structure > Plan analytique : sections regroupées par plan (agences, activités...)."""

    plan = models.CharField("Plan analytique", max_length=50, default="Agences")
    code = models.CharField(max_length=20, unique=True)
    intitule = models.CharField(max_length=100)
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ["plan", "code"]
        verbose_name = "Section analytique"
        verbose_name_plural = "Plan analytique"

    def __str__(self):
        return f"{self.code} - {self.intitule}"


class Ecriture(models.Model):
    """Pièce comptable : ensemble de lignes équilibrées passées dans un journal."""

    STATUT_BROUILLARD = "BROUILLARD"
    STATUT_VALIDEE = "VALIDEE"
    STATUTS = [(STATUT_BROUILLARD, "Brouillard"), (STATUT_VALIDEE, "Validée")]

    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="ecritures")
    exercice = models.ForeignKey("core.Exercice", on_delete=models.PROTECT, related_name="ecritures")
    numero = models.CharField("N° pièce", max_length=30, unique=True)
    date = models.DateField()
    libelle = models.CharField(max_length=200)
    reference = models.CharField("Référence", max_length=50, blank=True)
    statut = models.CharField(max_length=12, choices=STATUTS, default=STATUT_BROUILLARD)
    origine = models.CharField(max_length=50, blank=True, help_text="Document commercial à l'origine")
    source_cle = models.CharField("Clé dans le dossier d'origine", max_length=80, blank=True, db_index=True)
    source_empreinte = models.CharField(max_length=64, blank=True)
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    site_origine = models.CharField("Site d'origine", max_length=10, blank=True,
                                    help_text="Vide : écriture de ce dossier ; sinon reçue d'une agence (consolidation)")
    cree_le = models.DateTimeField(auto_now_add=True)
    cree_par = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Créé par")

    class Meta:
        ordering = ["-date", "-numero"]
        verbose_name = "Écriture"

    def __str__(self):
        return f"{self.numero} - {self.libelle}"

    def totaux(self):
        agg = self.lignes.aggregate(d=Sum("debit"), c=Sum("credit"))
        return agg["d"] or ZERO, agg["c"] or ZERO

    @property
    def total_debit(self):
        return self.totaux()[0]

    @property
    def total_credit(self):
        return self.totaux()[1]

    @property
    def equilibree(self):
        debit, credit = self.totaux()
        return debit == credit and debit > 0

    def valider(self):
        from apps.core.synchronisation import verifier_saisie
        from apps.core.models import Exercice

        alias=self._state.db or 'default'
        # Même ordre que la clôture : exercice, puis pièce. L'instance du navigateur peut être périmée.
        exercice_id=type(self).objects.using(alias).values_list('exercice_id',flat=True).get(pk=self.pk)
        with transaction.atomic(using=alias):
            exercice=Exercice.objects.using(alias).select_for_update().get(pk=exercice_id)
            courante=type(self).objects.using(alias).select_for_update().get(pk=self.pk)
            if courante.statut==self.STATUT_VALIDEE:
                self.statut=courante.statut
                return
            if courante.exercice_id!=exercice.pk:
                raise ValidationError("La pièce a changé d'exercice : rechargez-la avant validation.")
            verifier_saisie("la saisie des écritures")
            if exercice.cloture:
                raise ValidationError("L'exercice est clôturé.")
            if not exercice.date_debut<=courante.date<=exercice.date_fin:
                raise ValidationError("La date de l'écriture est hors des bornes de son exercice.")
            journal=Journal.objects.using(alias).select_for_update().get(pk=courante.journal_id)
            journal.verifier_periode(courante.date)
            for ligne in courante.lignes.all():
                ligne.clean()
            if not courante.equilibree:
                debit,credit=courante.totaux()
                raise ValidationError(f"Écriture déséquilibrée : débit {debit} ≠ crédit {credit}.")
            courante.statut=self.STATUT_VALIDEE
            courante.save(using=alias,update_fields=['statut'])
            from apps.echanges.publication import publier_ecriture

            publier_ecriture(courante)
        self.statut=courante.statut


class LigneEcritureQuerySet(CompteQuerySet):
    """Même normalisation pour les lignes cherchées par numéro de compte (lignes.get(compte__numero="4111"))."""

    champ_numero = "compte__numero"


class LigneEcriture(models.Model):
    ecriture = models.ForeignKey(Ecriture, on_delete=models.CASCADE, related_name="lignes")
    compte = models.ForeignKey(Compte, on_delete=models.PROTECT, related_name="lignes")
    tiers = models.ForeignKey("commercial.Tiers", null=True, blank=True, on_delete=models.PROTECT, related_name="lignes_ecriture")
    libelle = models.CharField(max_length=200, blank=True)
    debit = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO)
    credit = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO)
    lettrage = models.CharField(max_length=10, blank=True, db_index=True)
    source_cle = models.CharField("Ligne d'origine", max_length=20, blank=True)
    section = models.ForeignKey(SectionAnalytique, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="lignes", verbose_name="Section analytique")
    vehicule = models.ForeignKey("transport.Vehicule", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="lignes_ecriture", verbose_name="Véhicule",
                                 help_text="Compte du véhicule : ses recettes et ses dépenses (grand livre et balance des véhicules)")
    employe = models.ForeignKey("personnel.Employe", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="lignes_ecriture", verbose_name="Employé")
    date_pointage = models.DateField("Pointé le", null=True, blank=True,
                                     help_text="Rapprochement bancaire : date du relevé sur lequel la ligne figure")

    objects = LigneEcritureQuerySet.as_manager()

    class Meta:
        ordering = ["id"]
        verbose_name = "Ligne d'écriture"

    def __str__(self):
        return f"{self.compte.numero} D:{self.debit} C:{self.credit}"

    def clean(self):
        if self.debit < 0 or self.credit < 0:
            raise ValidationError("Les montants doivent être positifs.")
        if self.debit and self.credit:
            raise ValidationError("Une ligne ne peut être à la fois au débit et au crédit.")
        if not self.debit and not self.credit:
            raise ValidationError("Saisir un montant au débit ou au crédit.")


class Budget(models.Model):
    """Budget d'un exercice, pour la société entière (axe vide) ou pour les éléments d'UN plan analytique.

    Un budget ne mélange jamais deux plans (on n'additionne pas des agences et des véhicules) ; plusieurs budgets
    peuvent coexister (société, agences, véhicules…). Montants positifs : produits (classe 7) et charges (classe 6).
    """

    BROUILLON, VALIDE = "BROUILLON", "VALIDE"
    STATUTS = [(BROUILLON, "En préparation"), (VALIDE, "Validé")]

    exercice = models.ForeignKey("core.Exercice", on_delete=models.PROTECT, related_name="budgets")
    nom = models.CharField(max_length=100)
    axe = models.CharField("Plan analytique", max_length=60, blank=True, help_text="Vide : budget de la société entière")
    statut = models.CharField(max_length=10, choices=STATUTS, default=BROUILLON)
    notes = models.TextField(blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)
    cree_par = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-exercice__date_debut", "nom"]
        unique_together = ("exercice", "nom")

    def __str__(self):
        return f"{self.nom} ({self.exercice})"


class LigneBudget(models.Model):
    """Un compte (ou une racine de comptes : 62, 6222000…) pour un élément du plan, mois par mois de l'exercice."""

    MOIS = [f"m{i:02d}" for i in range(1, 13)]

    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="lignes")
    element = models.CharField("Élément du plan", max_length=60, blank=True)
    compte = models.CharField("Compte ou racine", max_length=10)
    libelle = models.CharField(max_length=100, blank=True)
    m01 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m02 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m03 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m04 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m05 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m06 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m07 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m08 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m09 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m10 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m11 = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    m12 = models.DecimalField(max_digits=16, decimal_places=2, default=0)

    class Meta:
        ordering = ["element", "compte"]
        unique_together = ("budget", "element", "compte")

    def __str__(self):
        return f"{self.element or 'Société'} · {self.compte}"

    @property
    def produit(self):
        return self.compte.startswith("7")

    @property
    def mois(self):
        return [getattr(self, m) for m in self.MOIS]

    @property
    def total(self):
        return sum(self.mois, Decimal("0"))


class PrevisionTresorerie(models.Model):
    """Encaissement ou décaissement attendu, connu d'avance (échéance d'emprunt, impôt, loyer, apport…),
    unique ou répété chaque mois jusqu'à une date. Sert seulement à la trésorerie projetée : aucune écriture."""

    ENCAISSEMENT, DECAISSEMENT = "ENCAISSEMENT", "DECAISSEMENT"
    SENS = [(ENCAISSEMENT, "Encaissement"), (DECAISSEMENT, "Décaissement")]

    date = models.DateField("Date prévue")
    libelle = models.CharField("Libellé", max_length=100)
    sens = models.CharField(max_length=12, choices=SENS, default=DECAISSEMENT)
    montant = models.DecimalField(max_digits=16, decimal_places=2)
    mensuelle = models.BooleanField("Chaque mois", default=False)
    jusqu_au = models.DateField("Jusqu'au", null=True, blank=True)
    cree_par = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["date", "libelle"]

    def __str__(self):
        return f"{self.date:%d/%m/%Y} {self.libelle} {self.montant}"

    def occurrences(self, debut, fin):
        """Dates de la prévision comprises entre debut et fin."""
        import calendar

        dates, d, rang = [], self.date, 0
        while d <= fin and (rang == 0 or self.mensuelle) and (self.jusqu_au is None or d <= self.jusqu_au):
            if d >= debut:
                dates.append(d)
            rang += 1
            a, m = self.date.year + (self.date.month - 1 + rang) // 12, (self.date.month - 1 + rang) % 12 + 1
            d = self.date.replace(year=a, month=m, day=min(self.date.day, calendar.monthrange(a, m)[1]))
        return dates


class ScenarioFinancier(models.Model):
    """Projection de gestion enregistrée, calculée depuis le réel validé, sans aucune écriture comptable."""

    nom = models.CharField("Nom du scénario", max_length=100)
    reference_debut = models.DateField("Réel de référence — du")
    reference_fin = models.DateField("Réel de référence — au")
    projection_debut = models.DateField(
        "Premier mois projeté",
        help_text="Premier jour d'un mois, après la période de référence.",
    )
    nombre_mois = models.PositiveSmallIntegerField(
        "Horizon (mois)", default=12,
        validators=[MinValueValidator(1), MaxValueValidator(36)],
    )
    croissance_produits_pct = models.DecimalField(
        "Croissance mensuelle des produits (%)", max_digits=7, decimal_places=3, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("-99.999")), MaxValueValidator(Decimal("999.999"))],
        help_text="Hypothèse composée chaque mois, non fiscale.",
    )
    croissance_charges_pct = models.DecimalField(
        "Croissance mensuelle des charges (%)", max_digits=7, decimal_places=3, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("-99.999")), MaxValueValidator(Decimal("999.999"))],
        help_text="Hypothèse composée chaque mois, non fiscale.",
    )
    pas_sensibilite_pct = models.DecimalField(
        "Pas de sensibilité (points de %)", max_digits=6, decimal_places=3, default=Decimal("5"),
        validators=[MinValueValidator(Decimal("0.001")), MaxValueValidator(Decimal("100"))],
        help_text="Écart appliqué aux croissances pour les variantes prudente et favorable.",
    )
    base_produits_mensuels = models.DecimalField(
        "Base mensuelle moyenne des produits", max_digits=18, decimal_places=2, default=ZERO, editable=False,
    )
    base_charges_mensuelles = models.DecimalField(
        "Base mensuelle moyenne des charges", max_digits=18, decimal_places=2, default=ZERO, editable=False,
    )
    notes = models.TextField(blank=True)
    cree_par = models.CharField(max_length=150, blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-cree_le", "nom"]
        verbose_name = "Scénario financier"
        verbose_name_plural = "Scénarios financiers"
        constraints = [
            models.CheckConstraint(condition=models.Q(nombre_mois__gte=1, nombre_mois__lte=36), name="scn_mois_1_36"),
            models.CheckConstraint(condition=models.Q(croissance_produits_pct__gt=Decimal("-100")), name="scn_prod_gt_m100"),
            models.CheckConstraint(condition=models.Q(croissance_charges_pct__gt=Decimal("-100")), name="scn_chg_gt_m100"),
            models.CheckConstraint(
                condition=models.Q(pas_sensibilite_pct__gt=ZERO, pas_sensibilite_pct__lte=Decimal("100")),
                name="scn_sens_0_100",
            ),
            models.CheckConstraint(
                condition=models.Q(reference_debut__lte=models.F("reference_fin")),
                name="scn_ref_dates",
            ),
            models.CheckConstraint(
                condition=models.Q(projection_debut__gt=models.F("reference_fin")),
                name="scn_proj_apres_ref",
            ),
            models.CheckConstraint(condition=models.Q(base_produits_mensuels__gte=ZERO), name="scn_base_prod_pos"),
            models.CheckConstraint(condition=models.Q(base_charges_mensuelles__gte=ZERO), name="scn_base_chg_pos"),
        ]

    def __str__(self):
        return self.nom

    def clean(self):
        erreurs = {}
        if self.reference_debut and self.reference_fin and self.reference_debut > self.reference_fin:
            erreurs["reference_fin"] = "La fin de référence doit être postérieure ou égale au début."
        if self.projection_debut:
            if self.projection_debut.day != 1:
                erreurs["projection_debut"] = "La projection doit commencer le premier jour d'un mois."
            if self.reference_fin and self.projection_debut <= self.reference_fin:
                erreurs["projection_debut"] = "La projection doit commencer après la période de référence."
        if self.nombre_mois is not None and not 1 <= self.nombre_mois <= 36:
            erreurs["nombre_mois"] = "L'horizon doit être compris entre 1 et 36 mois."
        if self.croissance_produits_pct is not None and self.croissance_produits_pct <= Decimal("-100"):
            erreurs["croissance_produits_pct"] = "La baisse mensuelle des produits doit rester supérieure à -100 %."
        if self.croissance_charges_pct is not None and self.croissance_charges_pct <= Decimal("-100"):
            erreurs["croissance_charges_pct"] = "La baisse mensuelle des charges doit rester supérieure à -100 %."
        if self.pas_sensibilite_pct is not None and not ZERO < self.pas_sensibilite_pct <= Decimal("100"):
            erreurs["pas_sensibilite_pct"] = "Le pas de sensibilité doit être supérieur à 0 et au plus égal à 100 points."
        if self.base_produits_mensuels is not None and self.base_produits_mensuels < ZERO:
            erreurs["base_produits_mensuels"] = "La base des produits ne peut pas être négative."
        if self.base_charges_mensuels is not None and self.base_charges_mensuels < ZERO:
            erreurs["base_charges_mensuels"] = "La base des charges ne peut pas être négative."
        if erreurs:
            raise ValidationError(erreurs)

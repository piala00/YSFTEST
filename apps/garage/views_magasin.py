"""Écrans du magasin : articles et stock, achats (stock, véhicule, immobilisation), sorties."""
import datetime
from decimal import Decimal, InvalidOperation

from django.db.models import Q

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render

from apps.commercial.models import Tiers
from apps.comptabilite.models import Compte, Journal
from apps.core.models import Exercice
from apps.transport.models import Vehicule

from .models_magasin import (AchatMagasin, AffectationPlusValueReinvestissement, ArticleMagasin,
                             AjustementDepreciationImmobilisation, DotationAmortissement,
                             EngagementPlusValueReinvestissement, Immobilisation, LigneAchatMagasin,
                             MouvementMagasin, ReprisePlusValueAmortissement,
                             ReprisePlusValueNonRemploi, SortieImmobilisation,
                             affecter_remploi_plus_value, comptabiliser_ajustement_depreciation,
                             comptabiliser_decomptabilisation, comptabiliser_dotation,
                             comptabiliser_indemnite_assurance, comptabiliser_echange_immobilisation,
                             comptabiliser_reprise_non_remploi, comptabiliser_sortie,
                             constituer_engagement_plus_value, date_fin_amortissement,
                             enregistrer_cession, sortir)

LIGNES_ACHAT = 6


def _erreur(request, exc):
    messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))


def _decimal(valeur, defaut="0"):
    try:
        return Decimal(str(valeur if valeur is not None else "").replace(",", ".").replace(" ", "") or defaut)
    except InvalidOperation:
        raise ValidationError(f"Nombre invalide : {valeur}")


@login_required
def stock(request):
    """Articles du magasin, quantités et valeur au coût moyen ; création d'un article."""
    if request.method == "POST":
        try:
            code = request.POST.get("code", "").strip().upper()
            if not code or not request.POST.get("designation", "").strip():
                raise ValidationError("Indiquez le code et la désignation.")
            if ArticleMagasin.objects.filter(code=code).exists():
                raise ValidationError(f"Le code {code} existe déjà.")
            ArticleMagasin.objects.create(code=code, designation=request.POST["designation"].strip(),
                                          categorie=request.POST.get("categorie") or ArticleMagasin.PIECE,
                                          unite=request.POST.get("unite") or "pièce", seuil=_decimal(request.POST.get("seuil")))
            messages.success(request, f"Article {code} créé.")
        except ValidationError as exc:
            _erreur(request, exc)
        return redirect(request.path)
    articles = ArticleMagasin.objects.filter(actif=True).select_related("compte_stock", "compte_charge")
    return render(request, "garage/magasin_stock.html", {
        "articles": articles, "categories": ArticleMagasin.CATEGORIES,
        "valeur": sum((a.valeur for a in articles), Decimal(0))})


@login_required
def achats(request):
    return render(request, "garage/magasin_achats.html", {
        "achats": AchatMagasin.objects.select_related("fournisseur", "ecriture").prefetch_related("lignes")[:200]})


@login_required
def achat_nouveau(request):
    """Une facture d'achat : chaque ligne va au stock, à un véhicule précis, ou en immobilisation."""
    if request.method == "POST":
        try:
            achat = AchatMagasin(date=datetime.date.fromisoformat(request.POST.get("date") or datetime.date.today().isoformat()),
                                 fournisseur=Tiers.objects.filter(pk=request.POST.get("fournisseur") or None).first(),
                                 facture=request.POST.get("facture", "").strip(), paiement=request.POST.get("paiement") or AchatMagasin.COMPTE,
                                 caisse=Journal.objects.filter(pk=request.POST.get("caisse") or None).first(), cree_par=request.user)
            lignes = []
            for i in range(LIGNES_ACHAT):
                article = ArticleMagasin.objects.filter(pk=request.POST.get(f"article_{i}") or None).first()
                designation = request.POST.get(f"designation_{i}", "").strip()
                if not article and not designation:
                    continue
                lignes.append(LigneAchatMagasin(
                    destination=request.POST.get(f"destination_{i}") or LigneAchatMagasin.STOCK, article=article,
                    designation=designation, quantite=_decimal(request.POST.get(f"quantite_{i}"), "1"),
                    prix_unitaire=_decimal(request.POST.get(f"prix_{i}")),
                    vehicule=Vehicule.objects.filter(pk=request.POST.get(f"vehicule_{i}") or None).first(),
                    compte=Compte.objects.filter(numero=request.POST.get(f"compte_{i}", "").strip()).first()
                    if request.POST.get(f"compte_{i}", "").strip() else None))
            if not lignes:
                raise ValidationError("Ajoutez au moins une ligne.")
            from django.db import transaction

            with transaction.atomic():
                achat.save()
                for l in lignes:
                    l.achat = achat
                    l.save()
                achat.valider(request.user)
            messages.success(request, f"Achat {achat.numero} enregistré : {achat.total:,.0f} FCFA.".replace(",", " "))
            return redirect("garage:magasin_achats")
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
    return render(request, "garage/magasin_achat.html", {
        "lignes": range(LIGNES_ACHAT), "articles": ArticleMagasin.objects.filter(actif=True),
        "vehicules": Vehicule.objects.filter(actif=True),
        "comptes_2": Compte.objects.filter(actif=True, numero__startswith="2").order_by("numero"),
        "destinations": LigneAchatMagasin.DESTINATIONS,
        "fournisseurs": Tiers.objects.filter(type_tiers=Tiers.FOURNISSEUR, actif=True).order_by("nom"),
        "caisses": Journal.objects.filter(type_journal=Journal.TYPE_TRESORERIE, compte_tresorerie__isnull=False),
        "paiements": AchatMagasin.PAIEMENTS, "aujourdhui": datetime.date.today()})


@login_required
def sorties(request):
    """Sortie du stock : la charge passe au véhicule (ou à l'agence) au coût moyen."""
    if request.method == "POST":
        try:
            m = sortir(get_object_or_404(ArticleMagasin, pk=request.POST.get("article")), _decimal(request.POST.get("quantite"), "1"),
                       Vehicule.objects.filter(pk=request.POST.get("vehicule") or None).first(), request.POST.get("motif", ""),
                       utilisateur=request.user)
            messages.success(request, f"Sortie enregistrée : {m.montant:,.0f} FCFA.".replace(",", " "))
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
        return redirect(request.path)
    return render(request, "garage/magasin_sorties.html", {
        "mouvements": MouvementMagasin.objects.select_related("article", "vehicule", "ordre", "ecriture")[:300],
        "articles": ArticleMagasin.objects.filter(actif=True, quantite__gt=0), "vehicules": Vehicule.objects.filter(actif=True)})



def _selection(queryset, valeur, libelle, requis=False):
    if not valeur:
        if requis:
            raise ValidationError(f"Choisissez {libelle}.")
        return None
    objet = queryset.filter(pk=valeur).first()
    if objet is None:
        raise ValidationError(f"{libelle.capitalize()} introuvable ou indisponible.")
    return objet


@login_required
def immobilisations(request):
    fiches = Immobilisation.objects.select_related(
        "compte_immobilisation", "compte_amortissement", "vehicule", "sortie",
    ).prefetch_related("dotations")[:500]
    return render(request, "garage/immobilisations.html", {"fiches": fiches})


@login_required
def immobilisation_creer(request):
    if request.method == "POST":
        try:
            date_acquisition = datetime.date.fromisoformat(request.POST.get("date_acquisition", ""))
            date_service = request.POST.get("date_mise_en_service", "").strip()
            duree = request.POST.get("duree_mois", "").strip()
            fiche = Immobilisation(
                designation=request.POST.get("designation", "").strip(),
                reference_serie=request.POST.get("reference_serie", "").strip(),
                emplacement=request.POST.get("emplacement", "").strip(),
                date_acquisition=date_acquisition,
                date_mise_en_service=datetime.date.fromisoformat(date_service) if date_service else None,
                valeur_origine=_decimal(request.POST.get("valeur_origine")),
                valeur_residuelle=_decimal(request.POST.get("valeur_residuelle")),
                duree_mois=int(duree) if duree else None,
                mode_amortissement=request.POST.get("mode_amortissement", Immobilisation.LINEAIRE),
                unite_oeuvre_libelle=request.POST.get("unite_oeuvre_libelle", "").strip(),
                unites_oeuvre_prevues=(
                    _decimal(request.POST.get("unites_oeuvre_prevues"))
                    if request.POST.get("unites_oeuvre_prevues", "").strip() else None
                ),
                compte_immobilisation=_selection(Compte.objects.filter(actif=True, numero__startswith="2"),
                                                 request.POST.get("compte_immobilisation"), "le compte d'immobilisation", True),
                compte_amortissement=_selection(Compte.objects.filter(actif=True, numero__startswith="28"),
                                                request.POST.get("compte_amortissement"), "le compte 28"),
                compte_dotation=_selection(Compte.objects.filter(actif=True, numero__startswith="68"),
                                           request.POST.get("compte_dotation"), "le compte 68"),
                journal=_selection(Journal.objects.filter(type_journal=Journal.TYPE_OD),
                                   request.POST.get("journal"), "le journal OD"),
                vehicule=_selection(Vehicule.objects.filter(actif=True), request.POST.get("vehicule"), "le véhicule"),
                cree_par=request.user,
            )
            fiche.full_clean()
            fiche.save()
            messages.success(request, f"Immobilisation {fiche.numero} créée.")
            return redirect("garage:immobilisation_detail", pk=fiche.pk)
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
    return render(request, "garage/immobilisation_form.html", {
        "comptes_2": Compte.objects.filter(actif=True, numero__startswith="2"),
        "comptes_28": Compte.objects.filter(actif=True, numero__startswith="28"),
        "comptes_68": Compte.objects.filter(actif=True, numero__startswith="68"),
        "comptes_29": Compte.objects.filter(actif=True, numero__startswith="29"),
        "comptes_6914": Compte.objects.filter(actif=True, numero__startswith="6914"),
        "comptes_853": Compte.objects.filter(actif=True, numero__startswith="853"),
        "comptes_7914": Compte.objects.filter(actif=True, numero__startswith="7914"),
        "comptes_863": Compte.objects.filter(actif=True, numero__startswith="863"),
        "journaux_od": Journal.objects.filter(type_journal=Journal.TYPE_OD),
        "vehicules": Vehicule.objects.filter(actif=True),
        "modes_amortissement": Immobilisation.MODES_AMORTISSEMENT,
        "aujourdhui": datetime.date.today(),
    })


@login_required
def immobilisation_detail(request, pk):
    fiche = get_object_or_404(
        Immobilisation.objects.select_related(
            "compte_immobilisation", "compte_amortissement", "compte_dotation",
            "journal", "vehicule", "ligne_achat", "ecriture_acquisition",
            "sortie__ecriture_vente", "sortie__ecriture_sortie", "sortie__journal_vente", "sortie__journal_sortie",
            "sortie__ecriture_indemnite", "sortie__compte_produit_indemnite",
            "sortie__compte_contrepartie_indemnite", "sortie__tiers_assureur", "sortie__journal_indemnite",
            "sortie__echange__immobilisation_nouvelle", "sortie__echange__ecriture_reglement",
            "echange_entree__ancienne_sortie__immobilisation", "echange_entree__ecriture_reglement",
        ).prefetch_related("dotations__ecriture", "ajustements_depreciation__ecriture"),
        pk=pk,
    )
    dotations = list(fiche.dotations.all())
    ajustements = list(fiche.ajustements_depreciation.select_related("ecriture", "compte_depreciation", "compte_resultat"))
    sortie = getattr(fiche, "sortie", None)
    engagement_plus_value = None
    affectation_remploi = AffectationPlusValueReinvestissement.objects.filter(
        immobilisation_nouvelle=fiche,
    ).select_related("engagement__sortie__immobilisation").prefetch_related(
        "reprises__ecriture", "reprises__dotation",
    ).first()
    if sortie and sortie.type_sortie == SortieImmobilisation.CESSION and sortie.ecriture_sortie_id:
        engagement_plus_value = EngagementPlusValueReinvestissement.objects.filter(
            sortie=sortie,
        ).select_related(
            "compte_851", "compte_152", "compte_861", "journal", "ecriture_constitution",
        ).prefetch_related(
            "affectations__immobilisation_nouvelle",
            "affectations__reprises__ecriture",
            "affectations__reprises__dotation",
            "reprises_non_remploi__ecriture",
        ).first()
    date_constitution_defaut = None
    if sortie:
        exercice_cession = Exercice.objects.filter(
            date_debut__lte=sortie.date_sortie, date_fin__gte=sortie.date_sortie,
        ).first()
        if exercice_cession:
            date_constitution_defaut = exercice_cession.date_fin
    immobilisations_reemploi = Immobilisation.objects.none()
    if engagement_plus_value:
        immobilisations_reemploi = Immobilisation.objects.filter(
            ecriture_acquisition__isnull=False,
            date_acquisition__gte=engagement_plus_value.sortie.date_sortie,
            date_acquisition__lte=engagement_plus_value.date_limite_remploi,
            date_mise_en_service__isnull=False,
            duree_mois__gt=0,
            dotations__isnull=True,
            ajustements_depreciation__isnull=True,
            sortie__isnull=True,
            remplois_plus_value__isnull=True,
        ).exclude(pk=fiche.pk).order_by("date_acquisition", "numero").distinct()
    derniere = dotations[-1] if dotations else None
    prochaine_date = derniere.date_fin + datetime.timedelta(days=1) if derniere else fiche.date_mise_en_service
    fin_exclusive = None
    try:
        fin_exclusive = date_fin_amortissement(fiche)
    except ValidationError:
        pass
    sortie_en_attente = bool(sortie and not sortie.ecriture_sortie_id)
    date_limite_sortie = sortie.date_sortie - datetime.timedelta(days=1) if sortie_en_attente else None
    if (fiche.mode_amortissement == Immobilisation.UNITE_OEUVRE
            and fiche.unites_oeuvre_restantes is not None
            and fiche.unites_oeuvre_restantes <= Decimal("0")):
        prochaine_date = None
    if sortie_en_attente and prochaine_date:
        if prochaine_date > date_limite_sortie:
            prochaine_date = None
    if fin_exclusive and prochaine_date and prochaine_date >= fin_exclusive:
        prochaine_date = None
    return render(request, "garage/immobilisation_detail.html", {
        "fiche": fiche, "dotations": dotations, "ajustements_depreciation": ajustements,
        "echange_entree": getattr(fiche, "echange_entree", None),
        "echange_sortie": getattr(sortie, "echange", None) if sortie else None,
        "engagement_plus_value": engagement_plus_value,
        "affectation_remploi": affectation_remploi,
        "immobilisations_reemploi": immobilisations_reemploi,
        "date_constitution_defaut": date_constitution_defaut,
        "aujourdhui": datetime.date.today(),
        "comptes_851": Compte.objects.filter(actif=True, numero__startswith="851").order_by("numero"),
        "comptes_152": Compte.objects.filter(actif=True, numero__startswith="152").order_by("numero"),
        "comptes_861": Compte.objects.filter(actif=True, numero__startswith="861").order_by("numero"),
        "date_evaluation_defaut": (dotations[-1].date_fin if dotations else fiche.date_acquisition),
        # La reprise finale peut être datée du jour de sortie ; les dotations
        # restent bornées à la veille par date_limite_sortie.
        "date_limite_depreciation": sortie.date_sortie if sortie_en_attente else None,
        "prochaine_date": prochaine_date,
        "fin_exclusive": fin_exclusive, "sortie": sortie,
        "sortie_en_attente": sortie_en_attente, "date_limite_sortie": date_limite_sortie,
        "comptes_28": Compte.objects.filter(actif=True, numero__startswith="28"),
        "comptes_68": Compte.objects.filter(actif=True, numero__startswith="68"),
        "journaux_od": Journal.objects.filter(type_journal=Journal.TYPE_OD),
        "vehicules": Vehicule.objects.filter(actif=True),
        "comptes_81": Compte.objects.filter(actif=True, numero__startswith="81"),
        "comptes_82": Compte.objects.filter(actif=True, numero__startswith="82"),
        "comptes_654": Compte.objects.filter(actif=True, numero__startswith="654"),
        "comptes_754": Compte.objects.filter(actif=True, numero__startswith="754"),
        "comptes_485": Compte.objects.filter(actif=True, numero__startswith="485"),
        "comptes_414": Compte.objects.filter(actif=True, numero__startswith="414"),
        "comptes_5": Compte.objects.filter(actif=True, numero__startswith="5"),
        "comptes_443": Compte.objects.filter(actif=True, numero__startswith="443"),
        "journaux_vente": Journal.objects.filter(type_journal=Journal.TYPE_VENTE),
        "tiers_clients": Tiers.objects.filter(actif=True, type_tiers=Tiers.CLIENT),
        "tiers_assureurs": Tiers.objects.filter(actif=True, type_tiers=Tiers.FOURNISSEUR),
        "types_sortie": SortieImmobilisation.TYPES,
        "modes_comptables": SortieImmobilisation.MODES,
        "modes_amortissement": Immobilisation.MODES_AMORTISSEMENT,
        "unites_oeuvre_restantes": fiche.unites_oeuvre_restantes,
    })


@login_required
def immobilisation_configurer(request, pk):
    fiche = get_object_or_404(Immobilisation, pk=pk)
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    try:
        if SortieImmobilisation.objects.filter(immobilisation=fiche).exists():
            raise ValidationError("Une immobilisation sortie du patrimoine ne peut plus être reconfigurée.")
        date_service = request.POST.get("date_mise_en_service", "").strip()
        duree = request.POST.get("duree_mois", "").strip()
        nouvelles = {
            "date_mise_en_service": datetime.date.fromisoformat(date_service) if date_service else None,
            "valeur_residuelle": _decimal(request.POST.get("valeur_residuelle")),
            "duree_mois": int(duree) if duree else None,
            "mode_amortissement": request.POST.get("mode_amortissement", fiche.mode_amortissement),
            "unite_oeuvre_libelle": request.POST.get("unite_oeuvre_libelle", "").strip(),
            "unites_oeuvre_prevues": (
                _decimal(request.POST.get("unites_oeuvre_prevues"))
                if request.POST.get("unites_oeuvre_prevues", "").strip() else None
            ),
            "compte_amortissement": _selection(Compte.objects.filter(actif=True, numero__startswith="28"),
                                               request.POST.get("compte_amortissement"), "le compte 28"),
            "compte_dotation": _selection(Compte.objects.filter(actif=True, numero__startswith="68"),
                                          request.POST.get("compte_dotation"), "le compte 68"),
            "journal": _selection(Journal.objects.filter(type_journal=Journal.TYPE_OD),
                                  request.POST.get("journal"), "le journal OD"),
            "vehicule": _selection(Vehicule.objects.filter(actif=True), request.POST.get("vehicule"), "le véhicule"),
            "reference_serie": request.POST.get("reference_serie", "").strip(),
            "emplacement": request.POST.get("emplacement", "").strip(),
        }
        if fiche.dotations.exists():
            champs_figes = ("date_mise_en_service", "valeur_residuelle", "duree_mois",
                            "mode_amortissement", "unite_oeuvre_libelle", "unites_oeuvre_prevues",
                            "compte_amortissement", "compte_dotation", "journal", "vehicule")
            if any(nouvelles[n] != getattr(fiche, n) for n in champs_figes):
                raise ValidationError(
                    "Les paramètres d'amortissement et l'affectation véhicule sont figés après la première dotation. "
                    "Passez une demande de correction pour rectifier l'historique."
                )
        for nom, valeur in nouvelles.items():
            setattr(fiche, nom, valeur)
        fiche.full_clean()
        fiche.save()
        messages.success(request, "Paramètres de l'immobilisation enregistrés.")
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)


@login_required
def immobilisation_dotation(request, pk):
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    fiche = get_object_or_404(Immobilisation, pk=pk)
    try:
        debut = datetime.date.fromisoformat(request.POST.get("date_debut", ""))
        fin = datetime.date.fromisoformat(request.POST.get("date_fin", ""))
        unites_saisies = request.POST.get("unites_oeuvre_consommees", "").strip()
        unites = _decimal(unites_saisies) if unites_saisies else None
        resultat = comptabiliser_dotation(
            fiche, debut, fin, request.user, unites_oeuvre_consommees=unites,
        )
        messages.success(request, f"Dotation {resultat.montant:,.0f} FCFA comptabilisée : {resultat.ecriture.numero}.".replace(",", " "))
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)



@login_required
def immobilisation_depreciation(request, pk):
    """Évalue l'actif et comptabilise la dotation ou la reprise calculée du compte 29."""
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    fiche = get_object_or_404(Immobilisation, pk=pk)
    try:
        date_evaluation = datetime.date.fromisoformat(request.POST.get("date_evaluation", ""))
        valeur_actuelle = _decimal(request.POST.get("valeur_actuelle"))
        mode = request.POST.get("mode_comptable", "").strip()
        compte_depreciation = _selection(
            Compte.objects.filter(actif=True, numero__startswith="29"),
            request.POST.get("compte_depreciation"), "le compte 29", True,
        )
        comptes_resultat = Compte.objects.filter(actif=True).filter(
            Q(numero__startswith="6914") | Q(numero__startswith="7914")
            | Q(numero__startswith="853") | Q(numero__startswith="863")
        )
        compte_resultat = _selection(
            comptes_resultat, request.POST.get("compte_resultat"), "le compte de résultat", True,
        )
        journal = _selection(
            Journal.objects.filter(type_journal=Journal.TYPE_OD),
            request.POST.get("journal"), "le journal OD", True,
        )
        resultat = comptabiliser_ajustement_depreciation(
            fiche, date_evaluation, valeur_actuelle, compte_depreciation,
            compte_resultat, journal, mode_comptable=mode,
            motif=request.POST.get("motif", ""), utilisateur=request.user,
        )
        messages.success(
            request,
            f"{resultat.get_mouvement_display()} de dépréciation {resultat.montant:,.0f} FCFA "
            f"comptabilisée : pièce {resultat.ecriture.numero}.".replace(",", " "),
        )
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)


@login_required
def immobilisation_sortie(request, pk):
    """Cession ou mise au rebut : facture de vente et sortie du patrimoine atomiques."""
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    fiche = get_object_or_404(Immobilisation, pk=pk)
    try:
        type_sortie = request.POST.get("type_sortie", "").strip()
        date_sortie = datetime.date.fromisoformat(request.POST.get("date_sortie", ""))
        date_facture = (
            datetime.date.fromisoformat(request.POST.get("date_facture", "") or request.POST.get("date_sortie", ""))
            if type_sortie == SortieImmobilisation.CESSION else None
        )
        journal_sortie = Journal.objects.filter(
            pk=request.POST.get("journal_sortie") or None, type_journal=Journal.TYPE_OD,
        ).first()
        if journal_sortie is None:
            raise ValidationError("Choisissez un journal OD ouvert.")

        prix = _decimal(request.POST.get("prix_cession"))
        tva = _decimal(request.POST.get("montant_tva"))
        mode = request.POST.get("mode_comptable", "").strip()
        if mode not in (SortieImmobilisation.HAO, SortieImmobilisation.COURANTE):
            raise ValidationError("Choisissez explicitement le régime HAO ou cession courante (comptes 81/82 ou 654/754).")

        def compte_actif(prefixe, libelle):
            compte = Compte.objects.filter(
                pk=request.POST.get(libelle) or None, actif=True, numero__startswith=prefixe,
            ).first()
            if compte is None:
                raise ValidationError(f"Choisissez un compte actif commençant par {prefixe} ({libelle}).")
            return compte

        if type_sortie in (SortieImmobilisation.REBUT, SortieImmobilisation.REBUT_ASSURE):
            if mode == SortieImmobilisation.HAO:
                prefixe_rebut = "81"
            elif mode == SortieImmobilisation.COURANTE:
                prefixe_rebut = "654"
            else:
                raise ValidationError("Choisissez le traitement HAO (81) ou courant (654) pour la mise au rebut.")
            compte_valeur = compte_actif(prefixe_rebut, "compte_valeur_sortie")
            resultat = comptabiliser_sortie(
                fiche, type_sortie, date_sortie, journal_sortie, compte_valeur,
                utilisateur=request.user, mode_comptable=mode,
                reference_document=request.POST.get("reference_document", "").strip(),
                motif=request.POST.get("motif", "").strip(),
            )
        elif type_sortie == SortieImmobilisation.CESSION:
            if mode == SortieImmobilisation.HAO:
                prefixe_valeur, prefixe_produit = "81", "82"
            elif mode == SortieImmobilisation.COURANTE:
                prefixe_valeur, prefixe_produit = "654", "754"
            else:
                raise ValidationError("Choisissez le traitement HAO (81/82) ou courant (654/754).")
            compte_valeur = compte_actif(prefixe_valeur, "compte_valeur_sortie")
            compte_produit = compte_actif(prefixe_produit, "compte_produit_cession")
            compte_contrepartie = Compte.objects.filter(
                pk=request.POST.get("compte_contrepartie") or None, actif=True,
            ).first()
            if compte_contrepartie is None:
                raise ValidationError("Choisissez le compte 485 (HAO), 414 (cession courante) ou une trésorerie classe 5.")
            tiers = Tiers.objects.filter(
                pk=request.POST.get("tiers") or None, actif=True, type_tiers=Tiers.CLIENT,
            ).first()
            compte_tva = compte_actif("443", "compte_tva") if tva else None
            journal_vente = Journal.objects.filter(
                pk=request.POST.get("journal_vente") or None, type_journal=Journal.TYPE_VENTE,
            ).first()
            if journal_vente is None:
                raise ValidationError("Choisissez un journal de ventes ouvert.")
            arguments = dict(
                utilisateur=request.user, mode_comptable=mode, prix_cession=prix,
                montant_tva=tva, compte_produit_cession=compte_produit,
                compte_contrepartie=compte_contrepartie, compte_tva=compte_tva,
                tiers=tiers, journal_vente=journal_vente,
                reference_document=request.POST.get("reference_document", "").strip(),
                motif=request.POST.get("motif", "").strip(),
            )
            if date_facture < date_sortie:
                resultat = enregistrer_cession(
                    fiche, date_facture, date_sortie, journal_sortie, compte_valeur,
                    **arguments,
                )
            else:
                resultat = comptabiliser_sortie(
                    fiche, type_sortie, date_sortie, journal_sortie, compte_valeur,
                    date_facture=date_facture, **arguments,
                )
        else:
            raise ValidationError("Choisissez une cession ou une mise au rebut.")

        if resultat.ecriture_vente_id and resultat.ecriture_sortie_id:
            messages.success(
                request,
                f"Cession enregistrée. Facture {resultat.ecriture_vente.numero} ; "
                f"sortie du patrimoine {resultat.ecriture_sortie.numero}.",
            )
        elif resultat.ecriture_vente_id:
            messages.success(
                request,
                f"Facture {resultat.ecriture_vente.numero} enregistrée au {resultat.date_facture:%d/%m/%Y}. "
                f"Comptabilisez les dotations jusqu'au {resultat.date_sortie - datetime.timedelta(days=1):%d/%m/%Y}, "
                "puis validez la sortie OD.",
            )
        elif type_sortie == SortieImmobilisation.REBUT_ASSURE:
            messages.success(
                request,
                f"Destruction assurée enregistrée : sortie {resultat.ecriture_sortie.numero}. "
                "Comptabilisez l'indemnité lorsque l'accord de l'assureur est reconnu.",
            )
        else:
            messages.success(request, f"Mise au rebut enregistrée : {resultat.ecriture_sortie.numero}.")
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)




@login_required
def immobilisation_echange(request, pk):
    """Échange complet d'un actif : cession de l'ancien, acquisition du nouveau et compensation."""
    fiche = get_object_or_404(Immobilisation.objects.select_related("compte_immobilisation"), pk=pk)
    if SortieImmobilisation.objects.filter(immobilisation=fiche).exists():
        messages.error(request, "Cette immobilisation a déjà une sortie enregistrée ; elle ne peut plus être échangée.")
        return redirect("garage:immobilisation_detail", pk=pk)

    if request.method == "POST":
        try:
            date_facture = datetime.date.fromisoformat(request.POST.get("date_facture", ""))
            date_sortie = datetime.date.fromisoformat(request.POST.get("date_sortie", ""))
            date_reglement = datetime.date.fromisoformat(request.POST.get("date_reglement", ""))
            mode = request.POST.get("mode_comptable", "").strip()
            if mode not in (SortieImmobilisation.HAO, SortieImmobilisation.COURANTE):
                raise ValidationError("Choisissez le régime HAO (81/82) ou courant (654/754).")

            prix_reprise = _decimal(request.POST.get("prix_reprise_ht"))
            tva_reprise = _decimal(request.POST.get("montant_tva_reprise"))
            valeur_nouvelle = _decimal(request.POST.get("valeur_nouvelle"))
            tva_achat = _decimal(request.POST.get("montant_tva_achat"))
            soulte = valeur_nouvelle + tva_achat - prix_reprise - tva_reprise
            prefixe_valeur, prefixe_produit, prefixe_creance = (
                ("81", "82", "485") if mode == SortieImmobilisation.HAO else ("654", "754", "414")
            )

            def compte(prefixe, champ, libelle, requis=True):
                return _selection(
                    Compte.objects.filter(actif=True, numero__startswith=prefixe),
                    request.POST.get(champ), libelle, requis,
                )

            date_service = request.POST.get("date_mise_en_service", "").strip()
            duree = request.POST.get("duree_mois", "").strip()
            unites = request.POST.get("unites_oeuvre_prevues", "").strip()
            compte_tva_cession = compte("443", "compte_tva_cession", "le compte 443", True) if tva_reprise else None
            compte_tva_achat = compte("445", "compte_tva_achat", "le compte 445", True) if tva_achat else None
            journal_reglement_type = Journal.TYPE_TRESORERIE if soulte else Journal.TYPE_OD
            journaux_reglement = Journal.objects.filter(type_journal=journal_reglement_type)
            if soulte:
                journaux_reglement = journaux_reglement.filter(compte_tresorerie__isnull=False)

            resultat = comptabiliser_echange_immobilisation(
                immobilisation_ancienne=fiche,
                date_facture=date_facture,
                date_sortie=date_sortie,
                mode_comptable=mode,
                prix_reprise_ht=prix_reprise,
                montant_tva_reprise=tva_reprise,
                compte_valeur_sortie=compte(prefixe_valeur, "compte_valeur_sortie", f"le compte {prefixe_valeur}"),
                compte_produit_cession=compte(prefixe_produit, "compte_produit_cession", f"le compte {prefixe_produit}"),
                compte_contrepartie=compte(prefixe_creance, "compte_contrepartie", f"le compte {prefixe_creance}"),
                compte_tva_cession=compte_tva_cession,
                tiers_acquereur=_selection(
                    Tiers.objects.filter(actif=True, type_tiers=Tiers.CLIENT),
                    request.POST.get("tiers_acquereur"), "le client qui reprend l'ancien bien", True,
                ),
                journal_vente=_selection(
                    Journal.objects.filter(type_journal=Journal.TYPE_VENTE),
                    request.POST.get("journal_vente"), "le journal de ventes", True,
                ),
                journal_sortie=_selection(
                    Journal.objects.filter(type_journal=Journal.TYPE_OD),
                    request.POST.get("journal_sortie"), "le journal OD de sortie", True,
                ),
                reference_reprise=request.POST.get("reference_reprise", ""),
                designation_nouvelle=request.POST.get("designation_nouvelle", ""),
                valeur_nouvelle=valeur_nouvelle,
                compte_immobilisation_nouvelle=compte("2", "compte_immobilisation_nouvelle", "le compte d'immobilisation", True),
                fournisseur=_selection(
                    Tiers.objects.filter(actif=True, type_tiers=Tiers.FOURNISSEUR),
                    request.POST.get("fournisseur"), "le fournisseur du nouveau bien", True,
                ),
                compte_481=compte("481", "compte_481", "le compte 481"),
                journal_achat=_selection(
                    Journal.objects.filter(type_journal=Journal.TYPE_ACHAT),
                    request.POST.get("journal_achat"), "le journal d'achats", True,
                ),
                reference_facture_nouvelle=request.POST.get("reference_facture_nouvelle", ""),
                date_reglement=date_reglement,
                journal_reglement=_selection(
                    journaux_reglement, request.POST.get("journal_reglement"),
                    "le journal de règlement ou de compensation", True,
                ),
                reference_reglement=request.POST.get("reference_reglement", ""),
                montant_tva_achat=tva_achat,
                compte_tva_achat=compte_tva_achat,
                date_mise_en_service=datetime.date.fromisoformat(date_service) if date_service else None,
                valeur_residuelle=_decimal(request.POST.get("valeur_residuelle")),
                duree_mois=int(duree) if duree else None,
                mode_amortissement=request.POST.get("mode_amortissement", Immobilisation.LINEAIRE),
                unite_oeuvre_libelle=request.POST.get("unite_oeuvre_libelle", "").strip(),
                unites_oeuvre_prevues=_decimal(unites) if unites else None,
                compte_amortissement=compte("28", "compte_amortissement", "le compte 28", False),
                compte_dotation=compte("68", "compte_dotation", "le compte 68", False),
                journal_amortissement=_selection(
                    Journal.objects.filter(type_journal=Journal.TYPE_OD),
                    request.POST.get("journal_amortissement"), "le journal OD d'amortissement",
                ),
                vehicule=_selection(
                    Vehicule.objects.filter(actif=True), request.POST.get("vehicule"), "le véhicule",
                ),
                reference_serie=request.POST.get("reference_serie", ""),
                emplacement=request.POST.get("emplacement", ""),
                motif=request.POST.get("motif", ""),
                utilisateur=request.user,
            )
            sortie = resultat.ancienne_sortie
            if sortie.ecriture_sortie_id:
                messages.success(
                    request,
                    f"Échange comptabilisé : facture de reprise {sortie.ecriture_vente.numero}, "
                    f"sortie {sortie.ecriture_sortie.numero}, acquisition {resultat.ecriture_acquisition.numero}, "
                    f"compensation {resultat.ecriture_reglement.numero}.",
                )
            else:
                messages.success(
                    request,
                    f"Facture de reprise {sortie.ecriture_vente.numero} et acquisition "
                    f"{resultat.ecriture_acquisition.numero} comptabilisées. La sortie OD de l'ancien bien "
                    f"reste à effectuer au {sortie.date_sortie:%d/%m/%Y}, après les dotations jusqu'à la veille.",
                )
            return redirect("garage:immobilisation_detail", pk=resultat.immobilisation_nouvelle_id)
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)

    return render(request, "garage/immobilisation_echange.html", {
        "fiche": fiche,
        "donnees": request.POST,
        "aujourdhui": datetime.date.today().isoformat(),
        "modes_amortissement": Immobilisation.MODES_AMORTISSEMENT,
        "comptes_2": Compte.objects.filter(actif=True, numero__startswith="2").order_by("numero"),
        "comptes_28": Compte.objects.filter(actif=True, numero__startswith="28").order_by("numero"),
        "comptes_68": Compte.objects.filter(actif=True, numero__startswith="68").order_by("numero"),
        "comptes_81": Compte.objects.filter(actif=True, numero__startswith="81").order_by("numero"),
        "comptes_82": Compte.objects.filter(actif=True, numero__startswith="82").order_by("numero"),
        "comptes_654": Compte.objects.filter(actif=True, numero__startswith="654").order_by("numero"),
        "comptes_754": Compte.objects.filter(actif=True, numero__startswith="754").order_by("numero"),
        "comptes_485": Compte.objects.filter(actif=True, numero__startswith="485").order_by("numero"),
        "comptes_414": Compte.objects.filter(actif=True, numero__startswith="414").order_by("numero"),
        "comptes_443": Compte.objects.filter(actif=True, numero__startswith="443").order_by("numero"),
        "comptes_445": Compte.objects.filter(actif=True, numero__startswith="445").order_by("numero"),
        "comptes_481": Compte.objects.filter(actif=True, numero__startswith="481").order_by("numero"),
        "journaux_vente": Journal.objects.filter(type_journal=Journal.TYPE_VENTE),
        "journaux_achat": Journal.objects.filter(type_journal=Journal.TYPE_ACHAT),
        "journaux_od": Journal.objects.filter(type_journal=Journal.TYPE_OD),
        "journaux_tresorerie": Journal.objects.filter(
            type_journal=Journal.TYPE_TRESORERIE, compte_tresorerie__isnull=False,
        ),
        "clients": Tiers.objects.filter(actif=True, type_tiers=Tiers.CLIENT).order_by("nom"),
        "fournisseurs": Tiers.objects.filter(actif=True, type_tiers=Tiers.FOURNISSEUR).order_by("nom"),
        "vehicules": Vehicule.objects.filter(actif=True).order_by("immatriculation"),
    })


@login_required
def immobilisation_indemnite_assurance(request, pk):
    """Enregistre l'accord d'indemnisation après la sortie d'un bien détruit."""
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    sortie = get_object_or_404(
        SortieImmobilisation.objects.select_related("immobilisation"),
        immobilisation_id=pk,
    )
    try:
        date_indemnisation = datetime.date.fromisoformat(request.POST.get("date_indemnisation", ""))
        montant = _decimal(request.POST.get("montant_indemnite"))
        prefixe_produit = "82" if sortie.mode_comptable == SortieImmobilisation.HAO else "754"
        compte_produit = Compte.objects.filter(
            pk=request.POST.get("compte_produit_indemnite") or None,
            actif=True, numero__startswith=prefixe_produit,
        ).first()
        if compte_produit is None:
            raise ValidationError(f"Choisissez un compte de produit actif commençant par {prefixe_produit}.")
        compte_contrepartie = Compte.objects.filter(
            pk=request.POST.get("compte_contrepartie_indemnite") or None, actif=True,
        ).first()
        if compte_contrepartie is None:
            raise ValidationError("Choisissez le compte de créance ou de trésorerie de l'indemnité.")
        tiers_assureur = None
        if compte_contrepartie.numero.startswith("485") or compte_contrepartie.numero.startswith("414"):
            tiers_assureur = Tiers.objects.filter(
                pk=request.POST.get("tiers_assureur") or None,
                actif=True, type_tiers=Tiers.FOURNISSEUR,
            ).first()
            if tiers_assureur is None:
                raise ValidationError("Choisissez l'assureur dans les tiers fournisseurs actifs.")
        journal = Journal.objects.filter(
            pk=request.POST.get("journal_indemnite") or None, type_journal=Journal.TYPE_OD,
        ).first()
        if journal is None:
            raise ValidationError("Choisissez un journal OD ouvert.")
        resultat = comptabiliser_indemnite_assurance(
            sortie, date_indemnisation, montant, compte_produit, compte_contrepartie,
            journal, tiers_assureur=tiers_assureur,
            reference_indemnisation=request.POST.get("reference_indemnisation", ""),
            utilisateur=request.user,
        )
        messages.success(
            request,
            f"Indemnité d'assurance {resultat.montant_indemnite:,.0f} FCFA comptabilisée : "
            f"pièce {resultat.ecriture_indemnite.numero}.".replace(",", " "),
        )
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)


@login_required
def immobilisation_decomptabiliser(request, pk):
    """Finalise une cession facturée en passant la pièce OD à la date prévue."""
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    sortie = get_object_or_404(
        SortieImmobilisation.objects.select_related("immobilisation"),
        immobilisation_id=pk,
    )
    try:
        resultat = comptabiliser_decomptabilisation(sortie, request.user)
        messages.success(
            request,
            f"Sortie du patrimoine comptabilisée le {resultat.date_sortie:%d/%m/%Y} : "
            f"pièce OD {resultat.ecriture_sortie.numero}.",
        )
    except ValidationError as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)


@login_required
def immobilisation_plus_value_constituer(request, pk):
    """Constitue l'engagement 851/152 à la clôture, après confirmation fiscale explicite."""
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    sortie = get_object_or_404(SortieImmobilisation, immobilisation_id=pk)
    try:
        if request.POST.get("eligibilite_fiscale_confirmee") != "on":
            raise ValidationError("Confirmez l'éligibilité du dispositif selon la législation applicable.")
        date_constitution = datetime.date.fromisoformat(request.POST.get("date_constitution", ""))
        date_limite = datetime.date.fromisoformat(request.POST.get("date_limite_remploi", ""))
        montant = _decimal(request.POST.get("montant_engage"))
        engagement = constituer_engagement_plus_value(
            sortie, date_constitution, date_limite, montant,
            _selection(Compte.objects.filter(actif=True, numero__startswith="851"),
                       request.POST.get("compte_851"), "le compte 851", True),
            _selection(Compte.objects.filter(actif=True, numero__startswith="152"),
                       request.POST.get("compte_152"), "le compte 152", True),
            _selection(Compte.objects.filter(actif=True, numero__startswith="861"),
                       request.POST.get("compte_861"), "le compte 861", True),
            _selection(Journal.objects.filter(type_journal=Journal.TYPE_OD),
                       request.POST.get("journal"), "le journal OD", True),
            request.POST.get("reference_fiscale", ""),
            eligibilite_fiscale_confirmee=True, utilisateur=request.user,
        )
        messages.success(
            request,
            f"Engagement de réemploi {engagement.montant_engage:,.0f} FCFA constitué : "
            f"pièce {engagement.ecriture_constitution.numero}.".replace(",", " "),
        )
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)


@login_required
def immobilisation_plus_value_affecter(request, pk):
    """Affecte l'engagement à un actif acquis dans le délai et avant sa première dotation."""
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    engagement = get_object_or_404(
        EngagementPlusValueReinvestissement.objects.select_related("sortie__immobilisation"),
        sortie__immobilisation_id=pk,
    )
    try:
        nouvelle = get_object_or_404(
            Immobilisation, pk=request.POST.get("immobilisation_nouvelle") or None,
        )
        affectation = affecter_remploi_plus_value(
            engagement, nouvelle, _decimal(request.POST.get("montant_remploye")),
            request.POST.get("reference_remploi", ""), utilisateur=request.user,
        )
        messages.success(
            request,
            f"{affectation.montant_remploye:,.0f} FCFA affectés au nouvel actif "
            f"{affectation.immobilisation_nouvelle.numero}.".replace(",", " "),
        )
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)


@login_required
def immobilisation_plus_value_non_remploi(request, pk):
    """Reprend la fraction non affectée après la date limite saisie et validée."""
    if request.method != "POST":
        return redirect("garage:immobilisation_detail", pk=pk)
    engagement = get_object_or_404(
        EngagementPlusValueReinvestissement.objects.select_related("sortie__immobilisation"),
        sortie__immobilisation_id=pk,
    )
    try:
        date_reprise = datetime.date.fromisoformat(request.POST.get("date_reprise", ""))
        reprise = comptabiliser_reprise_non_remploi(
            engagement, date_reprise, request.POST.get("reference", ""),
            utilisateur=request.user,
        )
        messages.success(
            request,
            f"Fraction non réinvestie reprise : {reprise.montant:,.0f} FCFA, "
            f"pièce {reprise.ecriture.numero}.".replace(",", " "),
        )
    except (ValidationError, ValueError) as exc:
        _erreur(request, exc)
    return redirect("garage:immobilisation_detail", pk=pk)

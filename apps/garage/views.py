"""Logiciel Garage : carburant, réparations, échéances des véhicules."""
import datetime
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.comptabilite.models import Journal
from apps.transport.models import Vehicule

from .forms import (ActionPneuForm, ControleUsurePneuForm, LigneReparationForm, MontagePneuForm, OrdreForm, PneuForm, PleinForm)
from .models import ControleUsurePneu, OrdreReparation, Pneu, PleinCarburant

ZERO = Decimal("0")


def _date(request, cle, defaut):
    try:
        return datetime.date.fromisoformat(request.GET.get(cle) or "")
    except ValueError:
        return defaut


def _erreur(request, exc):
    messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))


@login_required
def pleins(request):
    fin = _date(request, "au", timezone.localdate())
    debut = _date(request, "du", fin.replace(day=1))
    qs = PleinCarburant.objects.filter(date__range=(debut, fin)).select_related("vehicule", "ecriture")
    if request.GET.get("vehicule"):
        qs = qs.filter(vehicule_id=request.GET["vehicule"])
    return render(request, "garage/pleins.html", {
        "pleins": qs, "du": debut, "au": fin, "vehicules": Vehicule.objects.all(), "vehicule": request.GET.get("vehicule", ""),
        "litres": sum((p.litres for p in qs), ZERO), "total": sum((p.montant for p in qs), ZERO)})


@login_required
def plein_form(request):
    initial = {"caisse": Journal.objects.filter(code="CA").first(), "vehicule": request.GET.get("vehicule"),
               "depart": request.GET.get("depart")}
    form = PleinForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        plein = form.save(commit=False)
        try:
            plein.enregistrer(request.user)
            conso = plein.consommation()
            messages.success(request, f"Plein {plein.numero} enregistré sur {plein.vehicule.immatriculation}"
                                      + (f" : {conso} L/100 km depuis le plein précédent." if conso else "."))
            return redirect("garage:pleins")
        except ValidationError as exc:
            _erreur(request, exc)
    return render(request, "core/form.html", {"form": form, "titre": "Saisir un plein de carburant"})


@login_required
def reparations(request):
    statut = request.GET.get("statut", OrdreReparation.OUVERT)
    qs = OrdreReparation.objects.select_related("vehicule").prefetch_related("lignes")
    if statut:
        qs = qs.filter(statut=statut)
    return render(request, "garage/reparations.html", {"ordres": qs[:300], "statut": statut, "statuts": OrdreReparation.STATUTS})


@login_required
def reparation_form(request):
    form = OrdreForm(request.POST or None, initial={"vehicule": request.GET.get("vehicule")})
    if request.method == "POST" and form.is_valid():
        ordre = form.save(commit=False)
        ordre.cree_par = request.user
        ordre.save()
        messages.success(request, f"Véhicule entré au garage : ordre {ordre.numero}. Ajoutez les pièces et travaux.")
        return redirect("garage:reparation", ordre.pk)
    return render(request, "core/form.html", {"form": form, "titre": "Entrée d'un véhicule au garage"})


@login_required
def reparation(request, pk):
    ordre = get_object_or_404(OrdreReparation.objects.select_related("vehicule"), pk=pk)
    form = LigneReparationForm(request.POST if request.POST.get("action") == "ligne" else None)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "ligne" and form.is_valid():
                ligne = form.save(commit=False)
                ordre.ajouter_ligne(ligne)
                return redirect("garage:reparation", ordre.pk)
            if action == "supprimer":
                ordre.supprimer_ligne(request.POST.get("ligne"))
                return redirect("garage:reparation", ordre.pk)
            if action == "cloturer":
                ordre.cloturer(caisse=Journal.objects.filter(pk=request.POST.get("caisse")).first(),
                               date=datetime.date.fromisoformat(request.POST["date"]) if request.POST.get("date") else None,
                               utilisateur=request.user)
                messages.success(request, f"Réparation terminée : {ordre.cout_comptabilise:,.0f} FCFA sur le véhicule {ordre.vehicule.immatriculation}.".replace(",", " "))
                return redirect("garage:reparation", ordre.pk)
            if action == "annuler":
                ordre.annuler()
                return redirect("garage:reparations")
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
    return render(request, "garage/reparation.html", {
        "ordre": ordre, "lignes": ordre.lignes.select_related("fournisseur"), "form": form,
        "caisses": Journal.objects.filter(type_journal=Journal.TYPE_TRESORERIE), "aujourdhui": timezone.localdate()})


@login_required
def consommation(request):
    """Carburant et consommation de chaque véhicule sur la période (relevés de compteur aux pleins)."""
    from apps.transport.etats import activite_vehicule

    fin = _date(request, "au", timezone.localdate())
    debut = _date(request, "du", fin.replace(day=1))
    lignes = [{"vehicule": v, **activite_vehicule(v, debut, fin)} for v in Vehicule.objects.filter(actif=True)]
    return render(request, "garage/consommation.html", {"du": debut, "au": fin, "lignes": lignes})


@login_required
def echeances(request):
    """Papiers des véhicules : assurance et visite technique expirées ou à renouveler."""
    vehicules = [(v, v.alertes()) for v in Vehicule.objects.filter(actif=True)]
    return render(request, "garage/echeances.html", {"vehicules": vehicules})



@login_required
def pneus(request):
    """Parc individuel des pneus, lié aux quantités réservées du magasin."""
    form = PneuForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        pneu = form.save(commit=False)
        try:
            pneu.enregistrer(request.user)
            messages.success(request, f"Pneu {pneu.numero} individualisé depuis le stock.")
            return redirect("garage:pneu_detail", pk=pneu.pk)
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
    statut = request.GET.get("statut", "")
    alerte = request.GET.get("alerte", "")
    controles = ControleUsurePneu.objects.select_related("vehicule").order_by("-date", "-pk")
    qs = Pneu.objects.select_related("article", "vehicule").prefetch_related(
        Prefetch("controles_usure", queryset=controles, to_attr="_controles_usure_prefetch")
    )
    if statut in dict(Pneu.STATUTS):
        qs = qs.filter(statut=statut)
    pneus_liste = list(qs[:500])
    alertes = sum(1 for pneu in pneus_liste if pneu.alerte_remplacement)
    if alerte == "1":
        pneus_liste = [pneu for pneu in pneus_liste if pneu.alerte_remplacement]
    return render(request, "garage/pneus.html", {
        "pneus": pneus_liste, "form": form, "statut": statut, "statuts": Pneu.STATUTS,
        "alerte": alerte, "alertes_remplacement": alertes,
    })


@login_required
def pneu_detail(request, pk):
    pneu = get_object_or_404(Pneu.objects.select_related("article", "vehicule"), pk=pk)
    action = request.POST.get("action")
    montage_form = MontagePneuForm(
        request.POST if action == "monter" else None, initial={"date": timezone.localdate()},
    )
    action_form = ActionPneuForm(
        request.POST if action in ("demonter", "reformer") else None, initial={"date": timezone.localdate()},
    )
    controle_usure_form = ControleUsurePneuForm(
        request.POST if action == "controle_usure" else None,
        initial={"date": timezone.localdate(), "kilometrage": pneu.kilometrage_pose},
    )
    if request.method == "POST":
        try:
            if action == "monter" and montage_form.is_valid():
                pneu.monter(
                    montage_form.cleaned_data["vehicule"], montage_form.cleaned_data["position"],
                    date=montage_form.cleaned_data["date"], kilometrage=montage_form.cleaned_data["kilometrage"],
                    motif=montage_form.cleaned_data["motif"], utilisateur=request.user,
                )
                messages.success(request, f"Pneu {pneu.numero} monté sur {pneu.vehicule.immatriculation}.")
                return redirect("garage:pneu_detail", pk=pneu.pk)
            if action == "demonter" and action_form.is_valid():
                if action_form.cleaned_data["kilometrage"] is None:
                    raise ValidationError("Indiquez le kilométrage au démontage.")
                pneu.demonter(
                    date=action_form.cleaned_data["date"], kilometrage=action_form.cleaned_data["kilometrage"],
                    motif=action_form.cleaned_data["motif"], utilisateur=request.user,
                )
                messages.success(request, f"Pneu {pneu.numero} déposé ; kilométrage cumulé mis à jour.")
                return redirect("garage:pneu_detail", pk=pneu.pk)
            if action == "reformer" and action_form.is_valid():
                pneu.reformer(
                    date=action_form.cleaned_data["date"], kilometrage=action_form.cleaned_data["kilometrage"],
                    motif=action_form.cleaned_data["motif"], utilisateur=request.user,
                )
                messages.success(request, f"Pneu {pneu.numero} réformé.")
                return redirect("garage:pneu_detail", pk=pneu.pk)
            if action == "controle_usure" and controle_usure_form.is_valid():
                controle = pneu.enregistrer_controle_usure(
                    date=controle_usure_form.cleaned_data["date"],
                    kilometrage=controle_usure_form.cleaned_data["kilometrage"],
                    profondeur_mm=controle_usure_form.cleaned_data["profondeur_mm"],
                    motif=controle_usure_form.cleaned_data["motif"], utilisateur=request.user,
                )
                if controle.alerte_remplacement:
                    messages.warning(
                        request,
                        f"Remplacement à prévoir : {controle.profondeur_mm} mm, seuil {controle.seuil_applique_mm} mm.",
                    )
                else:
                    messages.success(request, f"Contrôle enregistré : {controle.profondeur_mm} mm.")
                return redirect("garage:pneu_detail", pk=pneu.pk)
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
    pneu.refresh_from_db()
    pneu._controles_usure_prefetch = list(
        pneu.controles_usure.select_related("vehicule", "cree_par").order_by("-date", "-pk")
    )
    return render(request, "garage/pneu_detail.html", {
        "pneu": pneu,
        "historique": pneu.mouvements.select_related("vehicule", "ecriture", "cree_par").all(),
        "controles_usure": pneu._controles_usure_prefetch,
        "montage_form": montage_form, "action_form": action_form,
        "controle_usure_form": controle_usure_form,
    })

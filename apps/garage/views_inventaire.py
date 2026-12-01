"""Écrans de recensement physique des immobilisations."""
import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models_inventaire import (
    InventairePhysiqueImmobilisation,
    cloturer_inventaire_physique,
    enregistrer_observation_inventaire,
    ouvrir_inventaire_physique,
)


def _erreur(request, exc):
    messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))


@login_required
def inventaires_physiques(request):
    inventaires = InventairePhysiqueImmobilisation.objects.prefetch_related("lignes")[:100]
    return render(request, "garage/inventaires_physiques.html", {
        "inventaires": inventaires,
        "aujourdhui": timezone.localdate(),
    })


@login_required
def inventaire_physique_creer(request):
    if request.method == "POST":
        try:
            date_inventaire = datetime.date.fromisoformat(request.POST.get("date_inventaire", ""))
            inventaire = ouvrir_inventaire_physique(
                date_inventaire, request.POST.get("intitule", ""), utilisateur=request.user,
            )
            messages.success(
                request,
                f"Inventaire {inventaire.reference} ouvert : {inventaire.nombre_lignes} bien(s) à compter.",
            )
            return redirect("garage:inventaire_physique_detail", pk=inventaire.pk)
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
    return render(request, "garage/inventaire_physique_form.html", {
        "aujourdhui": timezone.localdate(),
    })


@login_required
def inventaire_physique_detail(request, pk):
    inventaire = get_object_or_404(
        InventairePhysiqueImmobilisation.objects.prefetch_related("lignes__immobilisation"),
        pk=pk,
    )
    if request.method == "POST":
        try:
            action = request.POST.get("action", "")
            if action == "observer":
                valeur_presence = request.POST.get("present", "")
                if valeur_presence not in ("oui", "non"):
                    raise ValidationError("Indiquez si le bien a été retrouvé.")
                ligne = get_object_or_404(inventaire.lignes.all(), pk=request.POST.get("ligne"))
                enregistrer_observation_inventaire(
                    ligne,
                    present=(valeur_presence == "oui"),
                    etat=request.POST.get("etat", ""),
                    reference_serie_constatee=request.POST.get("reference_serie_constatee", ""),
                    emplacement_constate=request.POST.get("emplacement_constate", ""),
                    vehicule_immatriculation_constatee=request.POST.get("vehicule_immatriculation_constatee", ""),
                    commentaire=request.POST.get("commentaire", ""),
                    utilisateur=request.user,
                )
                messages.success(request, f"Observation enregistrée pour {ligne.numero}.")
            elif action == "cloturer":
                cloturer_inventaire_physique(inventaire, utilisateur=request.user)
                messages.success(request, f"Inventaire {inventaire.reference} clôturé.")
            else:
                raise ValidationError("Action d'inventaire inconnue.")
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
        return redirect("garage:inventaire_physique_detail", pk=pk)

    lignes = list(inventaire.lignes.select_related("immobilisation").order_by("numero", "pk"))
    return render(request, "garage/inventaire_physique_detail.html", {
        "inventaire": inventaire,
        "lignes": lignes,
        "nombre_comptees": sum(1 for ligne in lignes if ligne.present is not None),
        "nombre_absentes": sum(1 for ligne in lignes if ligne.present is False),
        "nombre_anomalies": sum(1 for ligne in lignes if ligne.ecarts and ligne.ecarts != ["NON_COMPTE"]),
        "aujourdhui": timezone.localdate(),
    })

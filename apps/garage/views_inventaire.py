"""Écrans de recensement physique des immobilisations."""
import datetime
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify

from apps.core import droits as d
from apps.reporting.exports import exporter_excel

from .models_inventaire import (
    InventairePhysiqueImmobilisation,
    cloturer_inventaire_physique,
    enregistrer_bien_non_reference_inventorie,
    enregistrer_observation_inventaire,
    ouvrir_inventaire_physique,
)


def _erreur(request, exc):
    messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))


def _peut_modifier(request):
    droits = getattr(request, "droits", None)
    return bool(droits and droits.permet("garage.immobilisations", d.ECRIRE))


@login_required
def inventaires_physiques(request):
    inventaires = InventairePhysiqueImmobilisation.objects.prefetch_related(
        "lignes", "biens_non_references",
    )[:100]
    return render(request, "garage/inventaires_physiques.html", {
        "inventaires": inventaires,
        "peut_modifier": _peut_modifier(request),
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
            if inventaire.nombre_lignes:
                message = f"Inventaire {inventaire.reference} ouvert : {inventaire.nombre_lignes} constat(s) à suivre."
            else:
                message = (
                    f"Inventaire {inventaire.reference} ouvert : aucun actif inscrit au registre "
                    "à cette date ; vous pouvez déclarer les biens trouvés sans fiche."
                )
            messages.success(request, message)
            return redirect("garage:inventaire_physique_detail", pk=inventaire.pk)
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
    return render(request, "garage/inventaire_physique_form.html", {
        "aujourdhui": timezone.localdate(),
    })


@login_required
def inventaire_physique_detail(request, pk):
    inventaire = get_object_or_404(InventairePhysiqueImmobilisation, pk=pk)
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
            elif action == "bien_non_reference":
                bien = enregistrer_bien_non_reference_inventorie(
                    inventaire,
                    uid=request.POST.get("uid"),
                    reference_constatee=request.POST.get("reference_constatee", ""),
                    designation=request.POST.get("designation", ""),
                    reference_serie_constatee=request.POST.get("reference_serie_constatee", ""),
                    emplacement_constate=request.POST.get("emplacement_constate", ""),
                    vehicule_immatriculation_constatee=request.POST.get("vehicule_immatriculation_constatee", ""),
                    etat=request.POST.get("etat", ""),
                    valeur_estimee=request.POST.get("valeur_estimee", ""),
                    commentaire=request.POST.get("commentaire", ""),
                    utilisateur=request.user,
                )
                messages.success(request, f"Bien trouvé sans fiche enregistré : {bien.designation}.")
            elif action == "cloturer":
                cloturer_inventaire_physique(inventaire, utilisateur=request.user)
                messages.success(request, f"Inventaire {inventaire.reference} clôturé.")
            else:
                raise ValidationError("Action d'inventaire inconnue.")
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
        return redirect("garage:inventaire_physique_detail", pk=pk)

    lignes = list(inventaire.lignes.select_related("immobilisation").order_by("numero", "pk"))
    biens_non_references = list(
        inventaire.biens_non_references.select_related("observe_par").order_by("designation", "pk")
    )
    nombre_anomalies = sum(
        1 for ligne in lignes
        if ligne.ecarts and ligne.ecarts != ["NON_COMPTE"]
    ) + len(biens_non_references)
    return render(request, "garage/inventaire_physique_detail.html", {
        "inventaire": inventaire,
        "lignes": lignes,
        "biens_non_references": biens_non_references,
        "nombre_comptees": sum(1 for ligne in lignes if ligne.present is not None) + len(biens_non_references),
        "nombre_absentes": sum(1 for ligne in lignes if ligne.present is False),
        "nombre_anomalies": nombre_anomalies,
        "peut_modifier": _peut_modifier(request),
        "aujourdhui": timezone.localdate(),
        "uid_bien_non_reference": str(uuid.uuid4()),
    })


@login_required
def inventaire_physique_export(request, pk):
    """Exporte les actifs et les biens découverts sans fiche, sans écriture comptable."""
    inventaire = get_object_or_404(InventairePhysiqueImmobilisation, pk=pk)
    lignes = inventaire.lignes.select_related(
        "immobilisation", "observe_par",
    ).order_by("numero", "pk")
    biens_non_references = inventaire.biens_non_references.select_related(
        "observe_par",
    ).order_by("designation", "pk")

    entetes = [
        "Type de constat", "UID immobilisation", "UID constat non référencé",
        "N° immobilisation / référence constatée", "Désignation",
        "Série attendue", "Emplacement attendu", "Véhicule attendu",
        "Valeur brute (FCFA)", "Amortissements cumulés (FCFA)",
        "Dépréciations cumulées (FCFA)", "VNC (FCFA)",
        "Valeur estimée (non comptabilisée)", "Présence", "État constaté",
        "Série constatée", "Emplacement constaté", "Véhicule constaté",
        "Écarts", "Commentaire", "Observé le", "Observé par",
    ]
    donnees = []

    def horodatage(valeur):
        if not valeur:
            return ""
        if timezone.is_aware(valeur):
            valeur = timezone.localtime(valeur)
        return valeur.strftime("%d/%m/%Y %H:%M:%S")

    for ligne in lignes:
        presence = (
            "Présent" if ligne.present is True
            else "Absent" if ligne.present is False
            else "À compter"
        )
        donnees.append([
            "Immobilisation",
            str(ligne.immobilisation.uid),
            "",
            ligne.numero,
            ligne.designation,
            ligne.reference_serie,
            ligne.emplacement,
            ligne.vehicule_immatriculation,
            ligne.valeur_origine,
            ligne.amortissements_cumules,
            ligne.depreciations_cumulees,
            ligne.valeur_nette_comptable,
            "",
            presence,
            ligne.get_etat_display() if ligne.etat else "",
            ligne.reference_serie_constatee,
            ligne.emplacement_constate,
            ligne.vehicule_immatriculation_constatee,
            ", ".join(ligne.ecarts) if ligne.present is not None else "",
            ligne.commentaire,
            horodatage(ligne.observe_le),
            str(ligne.observe_par) if ligne.observe_par_id else "",
        ])
    for bien in biens_non_references:
        donnees.append([
            "Bien trouvé sans fiche",
            "",
            str(bien.uid),
            bien.reference_constatee,
            bien.designation,
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            bien.valeur_estimee if bien.valeur_estimee is not None else "",
            "Trouvé",
            bien.get_etat_display(),
            bien.reference_serie_constatee,
            bien.emplacement_constate,
            bien.vehicule_immatriculation_constatee,
            "SANS_FICHE",
            bien.commentaire,
            horodatage(bien.observe_le),
            str(bien.observe_par) if bien.observe_par_id else "",
        ])

    criteres = [
        ("Référence", inventaire.reference),
        ("UID inventaire", str(inventaire.uid)),
        ("Date d'inventaire", inventaire.date_inventaire),
        ("Intitulé", inventaire.intitule),
        ("Statut", inventaire.get_statut_display()),
        ("Créé le", horodatage(inventaire.cree_le)),
        ("Créé par", str(inventaire.cree_par) if inventaire.cree_par_id else ""),
        ("Clôturé le", horodatage(inventaire.valide_le)),
        ("Clôturé par", str(inventaire.valide_par) if inventaire.valide_par_id else ""),
        ("Biens trouvés sans fiche", biens_non_references.count()),
        ("Ajustements comptables automatiques", "Aucun"),
    ]
    nom = slugify(inventaire.reference) or f"inventaire-{inventaire.pk}"
    return exporter_excel(
        f"inventaire-physique-{nom}", entetes, donnees, criteres,
    )

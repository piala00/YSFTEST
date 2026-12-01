"""Écrans de recensement physique des immobilisations."""
import datetime
from decimal import Decimal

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
    enregistrer_observation_inventaire,
    enregistrer_bien_decouvert_inventaire,
    ouvrir_inventaire_physique,
)


def _erreur(request, exc):
    messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))


def _peut_modifier(request):
    droits = getattr(request, "droits", None)
    return bool(droits and droits.permet("garage.immobilisations", d.ECRIRE))


@login_required
def inventaires_physiques(request):
    inventaires = InventairePhysiqueImmobilisation.objects.prefetch_related("lignes", "biens_decouverts")[:100]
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
            messages.success(
                request,
                f"Inventaire {inventaire.reference} ouvert : {inventaire.nombre_lignes} bien(s) du registre à compter. "
                "Vous pouvez aussi saisir les biens découverts sans fiche.",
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
        InventairePhysiqueImmobilisation.objects.prefetch_related(
            "lignes__immobilisation", "biens_decouverts__observe_par",
        ),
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
            elif action == "decouvert":
                bien = enregistrer_bien_decouvert_inventaire(
                    inventaire,
                    designation=request.POST.get("designation", ""),
                    quantite=request.POST.get("quantite", "1"),
                    unite=request.POST.get("unite", "unité"),
                    reference_serie=request.POST.get("reference_serie", ""),
                    emplacement=request.POST.get("emplacement", ""),
                    vehicule_immatriculation=request.POST.get("vehicule_immatriculation", ""),
                    etat=request.POST.get("etat", ""),
                    commentaire=request.POST.get("commentaire", ""),
                    utilisateur=request.user,
                )
                messages.success(request, f"Bien découvert {bien.reference} enregistré sans écriture comptable.")
            elif action == "cloturer":
                cloturer_inventaire_physique(inventaire, utilisateur=request.user)
                messages.success(request, f"Inventaire {inventaire.reference} clôturé.")
            else:
                raise ValidationError("Action d'inventaire inconnue.")
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
        return redirect("garage:inventaire_physique_detail", pk=pk)

    lignes = list(inventaire.lignes.select_related("immobilisation").order_by("numero", "pk"))
    biens_decouverts = list(inventaire.biens_decouverts.select_related("observe_par"))
    return render(request, "garage/inventaire_physique_detail.html", {
        "inventaire": inventaire,
        "lignes": lignes,
        "biens_decouverts": biens_decouverts,
        "nombre_comptees": sum(1 for ligne in lignes if ligne.present is not None),
        "nombre_absentes": sum(1 for ligne in lignes if ligne.present is False),
        "nombre_anomalies": (
            sum(1 for ligne in lignes if ligne.ecarts and ligne.ecarts != ["NON_COMPTE"])
            + len(biens_decouverts)
        ),
        "peut_modifier": _peut_modifier(request),
        "aujourdhui": timezone.localdate(),
    })


@login_required
def inventaire_physique_export(request, pk):
    """Exporte le registre, les constats et les biens sans fiche en lecture seule."""
    inventaire = get_object_or_404(InventairePhysiqueImmobilisation, pk=pk)
    lignes = inventaire.lignes.select_related(
        "immobilisation", "observe_par",
    ).order_by("numero", "pk")
    biens_decouverts = inventaire.biens_decouverts.select_related("observe_par").order_by("reference", "pk")

    entetes = [
        "Type de ligne", "UID immobilisation", "N° immobilisation / référence", "Désignation",
        "Quantité", "Unité", "Série attendue", "Emplacement attendu", "Véhicule attendu",
        "Valeur brute (FCFA)", "Amortissements cumulés (FCFA)",
        "Dépréciations cumulées (FCFA)", "VNC (FCFA)", "Présence",
        "État constaté", "Série constatée", "Emplacement constaté",
        "Véhicule constaté", "Écarts", "Commentaire", "Observé le", "Observé par",
    ]

    def horodatage(valeur):
        if not valeur:
            return ""
        if timezone.is_aware(valeur):
            valeur = timezone.localtime(valeur)
        return valeur.strftime("%d/%m/%Y %H:%M:%S")

    donnees = []
    for ligne in lignes:
        presence = (
            "Présent" if ligne.present is True
            else "Absent" if ligne.present is False
            else "À compter"
        )
        donnees.append([
            "Immobilisation du registre",
            str(ligne.immobilisation.uid),
            ligne.numero,
            ligne.designation,
            Decimal("1"),
            "unité",
            ligne.reference_serie,
            ligne.emplacement,
            ligne.vehicule_immatriculation,
            ligne.valeur_origine,
            ligne.amortissements_cumules,
            ligne.depreciations_cumulees,
            ligne.valeur_nette_comptable,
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

    for bien in biens_decouverts:
        donnees.append([
            "Bien découvert sans fiche",
            "",
            bien.reference,
            bien.designation,
            bien.quantite,
            bien.unite,
            "",
            "",
            "",
            None,
            None,
            None,
            None,
            "Découvert",
            bien.get_etat_display(),
            bien.reference_serie,
            bien.emplacement,
            bien.vehicule_immatriculation,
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
        ("Biens du registre", inventaire.lignes.count()),
        ("Biens découverts sans fiche", inventaire.biens_decouverts.count()),
        ("Créé le", horodatage(inventaire.cree_le)),
        ("Créé par", str(inventaire.cree_par) if inventaire.cree_par_id else ""),
        ("Clôturé le", horodatage(inventaire.valide_le)),
        ("Clôturé par", str(inventaire.valide_par) if inventaire.valide_par_id else ""),
    ]
    nom = slugify(inventaire.reference) or f"inventaire-{inventaire.pk}"
    return exporter_excel(
        f"inventaire-physique-{nom}", entetes, donnees, criteres,
    )

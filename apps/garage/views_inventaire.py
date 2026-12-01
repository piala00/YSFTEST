"""Écrans de recensement physique des immobilisations."""
import datetime
from decimal import Decimal
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify

from apps.core import droits as d
from apps.reporting.exports import exporter_excel
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.code128 import Code128
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .models_inventaire import (
    InventairePhysiqueImmobilisation,
    cloturer_inventaire_physique,
    enregistrer_observation_inventaire,
    enregistrer_bien_decouvert_inventaire,
    modifier_bien_decouvert_inventaire,
    annuler_bien_decouvert_inventaire,
    ouvrir_inventaire_physique,
)


def _erreur(request, exc):
    messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))


def _peut_modifier(request):
    droits = getattr(request, "droits", None)
    return bool(droits and droits.permet("garage.immobilisations", d.ECRIRE))


def _peut_supprimer(request):
    droits = getattr(request, "droits", None)
    return bool(droits and droits.permet("garage.immobilisations", d.SUPPRIMER))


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
            elif action == "modifier_decouvert":
                bien = get_object_or_404(
                    inventaire.biens_decouverts.all(), pk=request.POST.get("bien"),
                )
                modifier_bien_decouvert_inventaire(
                    bien,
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
                messages.success(request, f"Constat {bien.reference} corrigé ; son historique est conservé.")
            elif action == "annuler_decouvert":
                bien = get_object_or_404(
                    inventaire.biens_decouverts.all(), pk=request.POST.get("bien"),
                )
                annuler_bien_decouvert_inventaire(
                    bien, request.POST.get("motif_annulation", ""), utilisateur=request.user,
                )
                messages.success(request, f"Constat {bien.reference} annulé sans effacer son historique.")
            elif action == "cloturer":
                cloturer_inventaire_physique(inventaire, utilisateur=request.user)
                messages.success(request, f"Inventaire {inventaire.reference} clôturé.")
            else:
                raise ValidationError("Action d'inventaire inconnue.")
        except (ValidationError, ValueError) as exc:
            _erreur(request, exc)
        return redirect("garage:inventaire_physique_detail", pk=pk)

    lignes = list(inventaire.lignes.select_related("immobilisation").order_by("numero", "pk"))
    biens_decouverts = list(
        inventaire.biens_decouverts.filter(annule_le__isnull=True)
        .select_related("observe_par", "modifie_par").order_by("reference", "pk")
    )
    biens_decouverts_annules = list(
        inventaire.biens_decouverts.filter(annule_le__isnull=False)
        .select_related("observe_par", "modifie_par", "annule_par").order_by("reference", "pk")
    )
    return render(request, "garage/inventaire_physique_detail.html", {
        "inventaire": inventaire,
        "lignes": lignes,
        "biens_decouverts": biens_decouverts,
        "biens_decouverts_annules": biens_decouverts_annules,
        "peut_supprimer": _peut_supprimer(request),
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
def inventaire_physique_etiquettes_pdf(request, pk):
    """Imprime des étiquettes A4 QR + Code 128 pour le registre et les biens découverts actifs."""
    inventaire = get_object_or_404(InventairePhysiqueImmobilisation, pk=pk)
    lignes = list(
        inventaire.lignes.select_related("immobilisation").order_by("numero", "pk")
    )
    biens = list(
        inventaire.biens_decouverts.filter(annule_le__isnull=True).order_by("reference", "pk")
    )
    etiquettes = []
    for ligne in lignes:
        etiquettes.append({
            "type": "IMMOBILISATION",
            "uid": ligne.immobilisation.uid,
            "reference": ligne.numero,
            "designation": ligne.designation,
            "quantite": "1 unité",
            "emplacement": ligne.emplacement or "Non renseigné",
            "payload": f"ERP-OHADA:IMMOBILISATION:{ligne.immobilisation.uid}",
        })
    for bien in biens:
        etiquettes.append({
            "type": "BIEN DÉCOUVERT — SANS FICHE",
            "uid": bien.uid,
            "reference": bien.reference,
            "designation": bien.designation,
            "quantite": f"{bien.quantite} {bien.unite}",
            "emplacement": bien.emplacement or "Non renseigné",
            "payload": f"ERP-OHADA:BIEN-DECOUVERT:{bien.uid}",
        })

    tampon = BytesIO()
    pdf = canvas.Canvas(tampon, pagesize=A4, pageCompression=0)
    pdf.setTitle(f"Étiquettes inventaire {inventaire.reference}")
    page_width, page_height = A4
    marge_x, marge_y = 8 * mm, 8 * mm
    espace_x, espace_y = 4 * mm, 4 * mm
    largeur = (page_width - 2 * marge_x - espace_x) / 2
    hauteur = 66 * mm

    def texte(valeur, limite=54):
        brut = str(valeur or "").replace("\n", " ").strip()
        brut = brut.encode("cp1252", errors="replace").decode("cp1252")
        return brut if len(brut) <= limite else brut[:limite - 1] + "…"

    for index, etiquette in enumerate(etiquettes):
        if index and index % 8 == 0:
            pdf.showPage()
        colonne = index % 2
        rang = (index // 2) % 4
        x = marge_x + colonne * (largeur + espace_x)
        y = page_height - marge_y - (rang + 1) * hauteur - rang * espace_y

        pdf.saveState()
        pdf.setLineWidth(0.6)
        pdf.roundRect(x, y, largeur, hauteur, 2 * mm, stroke=1, fill=0)
        pdf.setFont("Helvetica-Bold", 7)
        pdf.drawString(x + 4 * mm, y + hauteur - 7 * mm, texte(etiquette["type"], 38))
        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(x + 4 * mm, y + hauteur - 15 * mm, texte(etiquette["reference"], 28))
        pdf.setFont("Helvetica", 7)
        pdf.drawString(x + 4 * mm, y + hauteur - 23 * mm, texte(etiquette["designation"], 42))
        pdf.setFont("Helvetica", 6)
        pdf.drawString(x + 4 * mm, y + hauteur - 30 * mm, texte(etiquette["quantite"], 28))
        pdf.drawString(x + 4 * mm, y + hauteur - 37 * mm, "Emplacement : " + texte(etiquette["emplacement"], 25))
        pdf.setFont("Helvetica", 5)
        pdf.drawString(x + 4 * mm, y + 17 * mm, "UID : " + str(etiquette["uid"]))
        pdf.drawString(x + 4 * mm, y + 12 * mm, "Inventaire : " + texte(inventaire.reference, 25))

        qr = QrCodeWidget(
            value=etiquette["payload"], barWidth=24 * mm, barHeight=24 * mm,
        )
        x0, y0, x1, y1 = qr.getBounds()
        dessin = Drawing(x1 - x0, y1 - y0)
        dessin.add(qr)
        renderPDF.draw(dessin, pdf, x + largeur - 29 * mm, y + hauteur - 31 * mm)

        code_barres = Code128(
            etiquette["reference"], barHeight=7 * mm,
            barWidth=0.20 * mm, humanReadable=False,
        )
        largeur_max = largeur - 8 * mm
        facteur = min(1.0, largeur_max / max(code_barres.width, 1))
        pdf.saveState()
        pdf.translate(x + 4 * mm, y + 4 * mm)
        pdf.scale(facteur, 1)
        code_barres.drawOn(pdf, 0, 0)
        pdf.restoreState()
        pdf.restoreState()

    if not etiquettes:
        pdf.setFont("Helvetica", 12)
        pdf.drawString(20 * mm, page_height - 30 * mm, "Aucune étiquette : cet inventaire ne contient aucun bien actif.")
    pdf.save()
    reponse = HttpResponse(tampon.getvalue(), content_type="application/pdf")
    nom = slugify(inventaire.reference) or f"inventaire-{inventaire.pk}"
    reponse["Content-Disposition"] = f'attachment; filename="etiquettes-inventaire-{nom}.pdf"'
    return reponse


@login_required
def inventaire_physique_export(request, pk):
    """Exporte le registre, les constats et les biens sans fiche en lecture seule."""
    inventaire = get_object_or_404(InventairePhysiqueImmobilisation, pk=pk)
    lignes = inventaire.lignes.select_related(
        "immobilisation", "observe_par",
    ).order_by("numero", "pk")
    biens_decouverts = inventaire.biens_decouverts.select_related(
        "observe_par", "modifie_par", "annule_par",
    ).order_by("reference", "pk")

    entetes = [
        "Type de ligne", "UID immobilisation", "N° immobilisation / référence", "Désignation",
        "Quantité", "Unité", "Série attendue", "Emplacement attendu", "Véhicule attendu",
        "Valeur brute (FCFA)", "Amortissements cumulés (FCFA)",
        "Dépréciations cumulées (FCFA)", "VNC (FCFA)", "Présence",
        "État constaté", "Série constatée", "Emplacement constaté",
        "Véhicule constaté", "Écarts", "Commentaire", "Observé le", "Observé par",
        "Statut du constat", "Motif d'annulation", "Modifié le", "Modifié par",
        "Annulé le", "Annulé par",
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
            "Registre",
            "",
            "",
            "",
            "",
            "",
        ])

    for bien in biens_decouverts:
        donnees.append([
            "Bien découvert sans fiche" if bien.annule_le is None else "Bien découvert annulé",
            str(bien.uid),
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
            "Découvert" if bien.annule_le is None else "Annulé",
            bien.get_etat_display(),
            bien.reference_serie,
            bien.emplacement,
            bien.vehicule_immatriculation,
            "SANS_FICHE" if bien.annule_le is None else "ANNULE",
            " ".join(part for part in (bien.commentaire, bien.motif_annulation) if part),
            horodatage(bien.observe_le),
            str(bien.observe_par) if bien.observe_par_id else "",
            "Actif" if bien.annule_le is None else "Annulé",
            bien.motif_annulation,
            horodatage(bien.modifie_le),
            str(bien.modifie_par) if bien.modifie_par_id else "",
            horodatage(bien.annule_le),
            str(bien.annule_par) if bien.annule_par_id else "",
        ])

    criteres = [
        ("Référence", inventaire.reference),
        ("UID inventaire", str(inventaire.uid)),
        ("Date d'inventaire", inventaire.date_inventaire),
        ("Intitulé", inventaire.intitule),
        ("Statut", inventaire.get_statut_display()),
        ("Biens du registre", inventaire.lignes.count()),
        ("Biens découverts actifs", inventaire.biens_decouverts.filter(annule_le__isnull=True).count()),
        ("Constats annulés", inventaire.biens_decouverts.filter(annule_le__isnull=False).count()),
        ("Créé le", horodatage(inventaire.cree_le)),
        ("Créé par", str(inventaire.cree_par) if inventaire.cree_par_id else ""),
        ("Clôturé le", horodatage(inventaire.valide_le)),
        ("Clôturé par", str(inventaire.valide_par) if inventaire.valide_par_id else ""),
    ]
    nom = slugify(inventaire.reference) or f"inventaire-{inventaire.pk}"
    return exporter_excel(
        f"inventaire-physique-{nom}", entetes, donnees, criteres,
    )

from django.db import migrations, models
import django.db.models.deletion


def reconstruire_rattachements_existants(apps, schema_editor):
    """Reconstitue les liens IM_CodeRattache depuis les instantanés déjà importés."""
    alias = schema_editor.connection.alias
    Immobilisation = apps.get_model("garage", "Immobilisation")
    Reprise = apps.get_model("garage", "RepriseSageImmobilisation")

    liens = list(
        Reprise.objects.using(alias).values(
            "source_dossier", "source_code", "immobilisation_id", "donnees_source",
        )
    )
    par_cle = {
        (lien["source_dossier"], lien["source_code"]): lien
        for lien in liens
    }
    parents = {}
    for lien in liens:
        fiche_source = (lien["donnees_source"] or {}).get("immobilisation") or {}
        parents[(lien["source_dossier"], lien["source_code"])] = str(
            fiche_source.get("IM_CodeRattache") or ""
        ).strip()

    fiches_a_modifier = []
    for lien in liens:
        dossier = lien["source_dossier"]
        code = lien["source_code"]
        parent_code = parents.get((dossier, code), "")
        if not parent_code:
            continue
        parent = par_cle.get((dossier, parent_code))
        if parent is None or parent["immobilisation_id"] == lien["immobilisation_id"]:
            continue

        # Ne réintroduire que les chaînes complètes, acycliques et conformes
        # à la profondeur maximale Sage de dix rattachements.
        courant = code
        visites = set()
        profondeur = 0
        valide = True
        while parents.get((dossier, courant), ""):
            if courant in visites:
                valide = False
                break
            visites.add(courant)
            courant = parents[(dossier, courant)]
            profondeur += 1
            if profondeur > 10 or (dossier, courant) not in par_cle:
                valide = False
                break
        if not valide:
            continue

        fiches_a_modifier.append(Immobilisation(
            pk=lien["immobilisation_id"],
            immobilisation_principale_id=parent["immobilisation_id"],
        ))

    if fiches_a_modifier:
        Immobilisation.objects.using(alias).bulk_update(
            fiches_a_modifier, ["immobilisation_principale"], batch_size=500,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("garage", "0018_marquer_immobilisations_sage_a_rapprocher"),
    ]

    operations = [
        migrations.AddField(
            model_name="immobilisation",
            name="immobilisation_principale",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="immobilisations_rattachees",
                to="garage.immobilisation",
                verbose_name="Immobilisation principale (rattachement Sage)",
            ),
        ),
        migrations.RunPython(
            reconstruire_rattachements_existants,
            migrations.RunPython.noop,
        ),
    ]

from django.urls import path

from apps.core.urls_communes import urls_communes

from . import views, views_inventaire, views_magasin

app_name = "garage"

urlpatterns = [
    *urls_communes("garage"),
    path("pleins/", views.pleins, name="pleins"),
    path("pleins/nouveau/", views.plein_form, name="plein_create"),
    path("reparations/", views.reparations, name="reparations"),
    path("reparations/nouvelle/", views.reparation_form, name="reparation_create"),
    path("reparations/<int:pk>/", views.reparation, name="reparation"),
    path("consommation/", views.consommation, name="consommation"),
    path("echeances/", views.echeances, name="echeances"),
    path("pneus/", views.pneus, name="pneus"),
    path("pneus/<int:pk>/", views.pneu_detail, name="pneu_detail"),
    path("magasin/", views_magasin.stock, name="magasin_stock"),
    path("magasin/achats/", views_magasin.achats, name="magasin_achats"),
    path("magasin/achats/nouveau/", views_magasin.achat_nouveau, name="magasin_achat"),
    path("magasin/sorties/", views_magasin.sorties, name="magasin_sorties"),
    path("immobilisations/", views_magasin.immobilisations, name="immobilisations"),
    path("inventaires-physiques/", views_inventaire.inventaires_physiques, name="inventaires_physiques"),
    path("inventaires-physiques/nouveau/", views_inventaire.inventaire_physique_creer, name="inventaire_physique_creer"),
    path("inventaires-physiques/<int:pk>/etiquettes.pdf", views_inventaire.inventaire_physique_etiquettes_pdf, name="inventaire_physique_etiquettes"),
    path("inventaires-physiques/<int:pk>/export.xlsx", views_inventaire.inventaire_physique_export, name="inventaire_physique_export"),
    path("inventaires-physiques/<int:pk>/", views_inventaire.inventaire_physique_detail, name="inventaire_physique_detail"),
    path("immobilisations/nouvelle/", views_magasin.immobilisation_creer, name="immobilisation_creer"),
    path("immobilisations/<int:pk>/", views_magasin.immobilisation_detail, name="immobilisation_detail"),
    path("immobilisations/<int:pk>/configurer/", views_magasin.immobilisation_configurer, name="immobilisation_configurer"),
    path("immobilisations/<int:pk>/dotation/", views_magasin.immobilisation_dotation, name="immobilisation_dotation"),
    path("immobilisations/<int:pk>/depreciation/", views_magasin.immobilisation_depreciation, name="immobilisation_depreciation"),
    path("immobilisations/<int:pk>/sortie/", views_magasin.immobilisation_sortie, name="immobilisation_sortie"),
    path("immobilisations/<int:pk>/echange/", views_magasin.immobilisation_echange, name="immobilisation_echange"),
    path("immobilisations/<int:pk>/plus-value/constituer/", views_magasin.immobilisation_plus_value_constituer, name="immobilisation_plus_value_constituer"),
    path("immobilisations/<int:pk>/plus-value/affecter/", views_magasin.immobilisation_plus_value_affecter, name="immobilisation_plus_value_affecter"),
    path("immobilisations/<int:pk>/plus-value/non-remploi/", views_magasin.immobilisation_plus_value_non_remploi, name="immobilisation_plus_value_non_remploi"),
    path("immobilisations/<int:pk>/indemnite-assurance/", views_magasin.immobilisation_indemnite_assurance, name="immobilisation_indemnite_assurance"),
    path("immobilisations/<int:pk>/decomptabiliser/", views_magasin.immobilisation_decomptabiliser, name="immobilisation_decomptabiliser"),
]

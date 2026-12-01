# Import transactionnel des immobilisations Sage 100

Date : 2 décembre 2026  
Branche : ccr-5592a371-fusjt2

## Périmètre livré

L'import crée ou met à jour les fiches garage.Immobilisation et un lien
RepriseSageImmobilisation par couple dossier source / code Sage. Il conserve
dans un champ JSON l'instantané de la fiche, de sa famille, de son lieu, des
séries, documents référencés, plans, ventilations, dotations, cessions,
historiques et virements de poste.

L'import est atomique et rejouable :
- même source et mêmes données : aucune nouvelle fiche ;
- source modifiée et fiche ERP inchangée depuis l'import : mise à jour ;
- fiche ERP modifiée manuellement : conflit explicite, sans écrasement ;
- un élément invalide bloque le lot avant la première écriture.

## Limites comptables explicites

Cette étape n'importe aucune écriture, dotation historique, cession ou solde
d'ouverture. Les instantanés historiques sont conservés mais ne sont pas
recomptabilisés. Le rapprochement du grand livre .MAE des comptes 2/28/29 et
l'import des soldes d'ouverture restent une étape distincte.

Les biens en crédit-bail/location sont refusés comme immobilisations détenues.
Tous les plans économiques, fiscaux, natifs et IFRS sont conservés dans
l'instantané, mais aucun n'est activé dans le modèle ERP à cette étape. Cela
évite de calculer une VNC erronée avant l'import équilibré des soldes d'ouverture
et des dotations historiques.

La date de mise en service est conservée même pour un bien non amortissable ;
elle ne suffit plus, à elle seule, à déclencher une configuration d'amortissement.

## Commandes

Simulation sans écriture (PowerShell) :

    python manage.py importer_reprise_sage_immobilisations "D:\Exports\IMO" "D:\Exports\rapport_imo.json" "D:\Exports\rapport_mae.json" "D:\Exports\mapping_comptes.csv" --source-dossier "GTC-IMO-2026" --rapport "D:\Exports\simulation_import.json"

Application après validation du rapport :

    python manage.py importer_reprise_sage_immobilisations "D:\Exports\IMO" "D:\Exports\rapport_imo.json" "D:\Exports\rapport_mae.json" "D:\Exports\mapping_comptes.csv" --source-dossier "GTC-IMO-2026" --appliquer --rapport "D:\Exports\import_fiches.json"

## Validation

Les tests automatisés utilisent des CSV synthétiques et une base Django migrée.
Aucune base Sage réelle n'a été importée ni modifiée dans cette recette.


## Sécurité de la phase d'ouverture

Chaque fiche créée porte le marqueur technique « reprise Sage à rapprocher ».
La liste et la fiche détail n'affichent pas la VNC comme définitive et signalent
les amortissements/dépréciations à reprendre. Les calculs et écritures de
dotation, dépréciation et sortie sont bloqués tant que les soldes d'ouverture
et les dotations historiques ne sont pas rapprochés. Le marqueur ne peut être
levé que par une phase comptable ultérieure, après contrôle des comptes 2/28/29.

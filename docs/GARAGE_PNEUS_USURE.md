# Contrôles d'usure et alertes de remplacement des pneus

## Règle métier
Chaque relevé est saisi sur un pneu actuellement monté et conserve le véhicule, la position, le kilométrage, la profondeur mesurée, la date et le seuil appliqué au moment du contrôle.

Le seuil initial de 3,0 mm est une **politique opérationnelle interne** modifiable par pneu. Il ne représente pas une limite réglementaire camerounaise ou internationale. La direction technique doit définir et valider ses seuils selon les pneumatiques, les usages et les prescriptions du constructeur.

## Cycle
1. Monter le pneu et enregistrer le kilométrage de pose.
2. Mesurer la profondeur de sculpture avec un instrument adapté.
3. Enregistrer la date, le kilométrage, la profondeur en millimètres et l'observation.
4. Déclencher une alerte lorsque la profondeur est inférieure ou égale au seuil historisé.
5. Programmer le remplacement ou la permutation ; aucune sortie de stock ni écriture comptable n'est créée par le contrôle lui-même.

## Intégrité
- Le kilométrage ne peut pas régresser par rapport à la pose, au dernier contrôle du pneu sur le véhicule, ni au dernier mouvement de ce pneu sur ce véhicule.
- La date ne peut pas régresser par rapport à la pose ou au dernier contrôle.
- Les contrôles sont immuables ; une correction se fait par un nouveau relevé, sans effacer la trace.
- Le seuil appliqué est copié dans le contrôle : modifier le seuil futur ne réécrit pas l'historique des alertes.

## Protection des journaux

Les mouvements de pneus et les relevés d'usure sont immuables au niveau des instances **et** du manager ORM Django : les appels `save()`/`delete()` sur une ligne existante ainsi que `QuerySet.update()`/`QuerySet.delete()` sont refusés. Une correction métier doit être ajoutée comme un nouvel événement ; les opérations SQL directes hors application restent du ressort des droits d'administration de la base.

## Implémentation
- Modèle : ControleUsurePneu.
- Migration : 0013_controles_usure_pneus.
- Interface : parc des pneus et fiche individuelle.
- Tests : cycle, seuil historisé, compteurs/dates régressifs, pneu non monté, liste et fiche ; ciblage SQLite et SQL Server.

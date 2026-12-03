# Diagnostic SQL Server — CI #1612 — 2026-12-02

## Périmètre et preuve

- Dépôt : piala00/YSFTEST
- Branche testée : ccr-5592a371-fusjt2
- HEAD testé : 39f4a846634d178c7946d966a53f72796d79c4c2
- Workflow : Contrôle #1612
- Run : https://github.com/piala00/YSFTEST/actions/runs/46949577280
- Conclusion : 9 jobs sur 9 en succès.
- La limite GNU reste `timeout --verbose --signal=TERM --kill-after=30s 16m` ; aucun allongement du délai.

## Résultats SQL Server 2022

Les deux jobs SQL Server ont terminé avec succès :

| Mesure | Shard 0 | Shard 1 |
|---|---:|---:|
| Tests chronométrés | 562 | 514 |
| Durée de la suite | 585,389 s | 591,681 s |
| Création de la base de test | 27,601 s | 29,093 s |
| Destruction de la base | 3,723 s | 3,198 s |
| Connexions alias default | 110 | 2 |
| Connexions tous alias (dont __no_db__) | 112 | 4 |
| Temps d'ouverture alias default | 0,294 s | 0,013 s |
| Requêtes alias default | 273 999 | 37 442 |
| Temps cumulé des requêtes | 193,242 s | 36,314 s |
| Blocs atomic alias default | 30 124 | 4 579 |

Les durées atomic cumulées sont inclusives : les blocs imbriqués se recouvrent. Elles ne représentent donc pas un temps mural à additionner.

## Lenteurs réellement observées

Shard 0 :
- Scénario trois dossiers, billets/colis et consolidation : 56,707 s.
- Génération/export/import/ouverture de dossier : 42,581 s.
- Synchronisation par relais : 31,495 s.
- Démarrage et administration : 21,865 s.
- Port dû après transvasement et frais : 18,753 s.
- Reprise Sage écran réservé administrateur : 15,684 s.
- Navigation reporting : 15,110 s.

Shard 1 :
- Migration SQLite → SQL Server → gestion → retour : 74,611 s.
- Simulation longue jusqu'à une date de fin partielle : 50,693 s.
- Copie miroir complète puis refus d'une base étrangère : 38,554 s.
- Demandes de correction : 25,143 s.
- SQL Server indisponible puis repli SQLite : 23,857 s.
- Simulation de deux mois sur deux exercices : 22,385 s.

## Analyse de cause

1. Les connexions ne sont pas le goulot principal : le temps cumulé d'ouverture est inférieur à 0,3 seconde par shard pour l'alias applicatif default.
2. La création/migration de la base de test coûte environ 28 à 29 secondes ; la destruction environ 3 à 4 secondes. Ce coût est mesuré séparément.
3. Le shard 0 exécute 273 999 requêtes pour 193,242 secondes cumulées dans le curseur SQL. Les scénarios multi-dossiers et reporting concentrent les durées.
4. Le shard 1 concentre notamment 34 603 requêtes et 23,447 secondes SQL dans la simulation longue ; le temps total du test (50,693 s) montre qu'une part significative reste hors attente directe du curseur SQL.
5. Les mesures de transaction montrent des scopes longs dans les fixtures de reporting et reprise Sage. Elles incluent les blocs imbriqués et ne prouvent pas, à elles seules, un verrou SQL bloquant.
6. Le runner émet les durées par test, corps de test, fixtures, connexions, fermetures, opérations atomic, erreurs et rollbacks. En cas de SIGTERM, il journalise le test inachevé, les ressources et les traces de pile.

## P0.3 — clôture N vers N+1

Le job Linux de ce même run a exécuté :
- 1 076 tests de suite en 221,398 s ;
- 14 tests de clôture N→N+1 en 89,742 s ;
- les tests de clôture utilisent deux bases réellement migrées par Django ;
- conclusion du job Linux : succès.

## Décision technique

Ne pas augmenter la limite de 16 minutes. Ne pas réduire la couverture, ni neutraliser les tests. Les prochaines optimisations doivent viser en priorité :
- le scénario inter-dossiers trois agences (56,707 s) ;
- la génération/export/import de dossier (42,581 s) ;
- la migration inter-moteurs SQLite/SQL Server (74,611 s) ;
- la simulation longue (50,693 s), en séparant le coût métier Python du coût SQL déjà instrumenté.

Avant toute optimisation, conserver les assertions métier et comparer les mêmes scénarios sur SQL Server 2022. Les mesures de ce rapport proviennent des journaux du run #1612, pas d'une estimation.

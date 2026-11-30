# Rééquilibrage SQL Server après CI #1147 — 29 novembre 2026

## Résultat confirmé sur le commit 9bf3af4

Run : https://github.com/piala00/YSFTEST/actions/runs/46306198772 — 9/9 jobs SUCCESS.

Les deux suites complètes terminent sans timeout :
- shard 0 : 386 tests en **637,064 s** ;
- shard 1 : 505 tests en **444,562 s**.

Le délai GNU reste **16 minutes**. Aucun code 124/137 n'est observé.

## Instrumentation : le temps n'est pas celui des connexions

| Mesure | Shard 0 | Shard 1 |
|---|---:|---:|
| Création base principale | 26,125 s | 21,330 s |
| Destruction base principale | 3,765 s | 8,778 s |
| Connexions ouvertes | 99 | 99 |
| Temps cumulé d'ouverture | 0,320 s | 0,239 s |
| Fermeture cumulée | 0,044 s | 0,032 s |
| Blocs atomic | 36 211 | 27 985 |
| Temps atomic inclusif | 1 332,528 s | 775,207 s |

Les temps atomic sont inclusifs et se recouvrent lorsqu'ils sont imbriqués ; ils ne sont pas additionnables comme temps mural. Le nombre et la durée d'ouverture des connexions ne signalent pas un goulot.

Le shard 0 exécute en plus les tests ciblés (coût/km, profil SQL, paie et immobilisations) puis un profil séparé de la simulation. Ce profil séparé crée sa propre base `test_ERP_ESSAI_SHARD_0_PROFILE`, démarre en 24,481 s, exécute le test en 117,548 s et détruit sa base en 3,260 s.

## Tests les plus coûteux dans la suite principale

Shard 0 :
- `SimulationLongueTransactionTests.test_jusqu_a_une_date_le_dernier_mois_s_arrete_a_ce_jour` : **117,110 s** ;
- `BaseSQLServerTests.test_sqlite_vers_sqlserver_puis_gestion_et_retour` : **69,363 s** ;
- miroir complet : 34,615 s ;
- simulation de deux mois : 23,179 s ;
- démarrage avec SQL Server indisponible : 22,208 s.

Shard 1 :
- génération/export/import de dossier : 31,543 s ;
- scénario interagences : 29,024 s ;
- contrôle de base SQLite : 28,915 s ;
- synchronisation par relais : 23,004 s.

Les fixtures de classe et le corps des tests sont instrumentés séparément. Les deux tests dominants du shard 0 sont donc identifiés comme des opérations de test, pas comme un coût de création de base ou de connexion.

## Correction d'ordonnancement publiée

Les deux classes indivisibles suivantes passent du shard 0 au shard 1 :
- `apps.transport.tests.SimulationLongueTransactionTests` ;
- `apps.core.tests_base_donnees.BaseSQLServerTests`.

Projection sur les durées #1147, avant confirmation :
- shard 0 : **450,591 s** ;
- shard 1 : **631,035 s**.

Le profil SQL isolé de la simulation reste sur le shard 0 afin de répartir les deux exécutions distinctes : projection des jobs complets (hors petites étapes ciblées) ≈ **568,139 s / 631,035 s**.

Aucun test n'est supprimé, ignoré ou raccourci. Aucun délai n'est augmenté. Les classes restent entières afin de préserver `setUpClass` et `tearDownClass`.

## Teardown SQL Server

Le marqueur `[SQL-DB-DROP-BATCH] backend=mssql-django same_batch=1` est présent sur les deux shards. Le journal ne contient pas le message moteur 913 « Could not find database ID ». Les `DBCC CHECKDB` exécutés sur les bases de recette contrôlées retournent zéro erreur.

## Recette Windows Transport

Le job Windows Transport de #1147 est SUCCESS. Les trois désinstallations contrôlées terminent avec `Removed all? Yes`. Inno Setup signale deux tentatives de suppression du dossier avec code 145 avant la réussite de sa nouvelle tentative ; le contrôle final d'absence du programme, du désinstallateur et du service passe. Ce message transitoire n'est donc pas présenté comme une suppression échouée.

Artefact de recette Transport du run #1147 : [archive Inno Setup](https://github.com/piala00/YSFTEST/actions/runs/46306198772/artifacts/15327599583).

Identité et clés fictives de CI uniquement. Aucun déploiement et aucune fusion.

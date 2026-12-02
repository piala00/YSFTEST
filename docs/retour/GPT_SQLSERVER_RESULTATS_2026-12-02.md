# Diagnostic des tests SQL Server — 2 décembre 2026

## Exécution de référence

- Dépôt : `piala00/YSFTEST`
- Branche de travail via PR : `gpt/p0-4-mapping-comptable-precis-20261202`
- Commit testé : `d21e0f9ec59191ed06683d6ed41558b078773b7c`
- GitHub Actions #1569 : https://github.com/piala00/YSFTEST/actions/runs/46890444885
- Résultat complet : 9/9 jobs réussis, sans fusion ni déploiement.

## Mesures SQL Server 2022

| Indicateur | Shard 0 | Shard 1 |
|---|---:|---:|
| Tests | 499 | 562 |
| Durée du runner | 532,020 s | 672,270 s |
| Connexions ouvertes | 101 | 112 |
| Temps cumulé d'ouverture | 0,304 s | 0,409 s |
| Temps cumulé de fermeture | 0,042 s | 0,050 s |
| Blocs transactionnels | 30 585 | 30 123 |
| Temps transactionnel inclusif | 1 068,068 s | 1 085,830 s |

Les durées transactionnelles sont inclusives : les blocs imbriqués se chevauchent, elles ne sont donc pas additionnables pour reconstituer le temps du runner. Les connexions ne sont pas le facteur dominant.

### Tests les plus coûteux du shard 1

| Test | Durée |
|---|---:|
| SQLite → SQL Server → gestion → retour | 76,859 s |
| Génération, export/import et ouverture d'un dossier | 44,944 s |
| Scénario interagences à trois dossiers | 42,180 s |
| Synchronisation par relais Internet | 35,745 s |
| Premier démarrage et administration | 23,030 s |
| Imprévus interagences | 20,335 s |
| Synchronisation de dossiers partagés | 17,023 s |

### Tests les plus coûteux du shard 0

| Test | Durée |
|---|---:|
| Simulation longue jusqu'à une date | 49,116 s |
| Vérification/réparation et changement de moteur | 39,181 s |
| Copie miroir complète puis refus d'une base étrangère | 38,365 s |
| SQL Server injoignable, retour sur SQLite | 23,791 s |
| Simulation sur deux mois | 21,635 s |

Le contrôle SQL Server a notamment confirmé `DBCC CHECKDB` avec **0 erreur trouvée et 0 erreur réparée** sur la base d'essai.

## Correctif d'ordonnancement publié dans le commit suivant

Le déséquilibre mesuré est de 140,250 secondes. Le test `BaseSQLServerTests` représente à lui seul 76,859 secondes : il est déplacé du shard 1 vers le shard 0. Les autres classes lourdes restent sur le shard 1 ; déplacer également le dossier généré et le premier démarrage aurait surchargé le shard 0.

Projection simple avant prise en compte des variations de fixtures : environ 608,879 s sur le shard 0 et 595,411 s sur le shard 1. La CI suivante doit confirmer la mesure.

- Le partitionnement reste par classe, fixtures indivisibles.
- Aucun test n'est supprimé, ignoré ou remplacé par une simulation.
- La commande GNU reste strictement limitée à 16 minutes :
  `timeout --verbose --signal=TERM --kill-after=30s 16m python -u tests_navigateur/sqlserver_test_runner.py`.
- Les diagnostics distinguent toujours durées de test, fixtures, créations/destructions de bases, connexions et transactions.

## P0.3 et Windows sur le même commit

- Clôture Django réellement migrée : 14 tests réussis en 67,854 s.
- L'EXE Transport a franchi le scénario de clôture N→N+1 et redémarrage.
- L'installateur Inno Setup Transport a réussi le contrôle du bouton « Copier le code », l'installation en service, la mise à jour et la désinstallation.
- Le diagnostic de nettoyage fictif ne signale aucune erreur.

Artefact installateur Transport de la CI #1569 : `ERP-OHADA-Transport-ESSAI-IDENTITE-FICTIVE-Installation`, 75 808 399 octets. SHA-256 de l'EXE extrait : `9c9ff75f07803b5ff2681ec623b0147f5690f04aac89f57183167c1170681565`.

L'artefact est une recette avec identité fictive, pas une licence de production.


## Correction du test de partition — CI #1571

Le premier passage de la CI #1571 a révélé une assertion de test devenue obsolète : `tests/test_sqlserver_runner_partition.py` attendait encore `BaseSQLServerTests` sur le shard 1, alors que la nouvelle répartition issue des mesures #1569 l'affecte au shard 0.

Le runner et le test dédié `tests_navigateur/test_sqlserver_sharding.py` étaient déjà cohérents. Seule cette troisième assertion n'avait pas été mise à jour. Le correctif aligne le test de partition sur la mesure CI #1569 ; il ne modifie ni le runner, ni les délais, ni la liste des tests. La CI complète est relancée sur le commit suivant.

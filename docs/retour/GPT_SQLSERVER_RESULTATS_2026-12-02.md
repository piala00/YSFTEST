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


## Validation complète — CI #1588, 2 décembre 2026

- Commit testé : `53ee5a5e66f55bff43f275a0cd57c15cdffa2347`.
- GitHub Actions #1588 : **9/9 jobs SUCCESS**, sans fusion ni déploiement.
- Audit JavaScript #211 : SUCCESS.
- URL : https://github.com/piala00/YSFTEST/actions/runs/46903170171

### SQL Server 2022 — mesures par shard

| Mesure | Shard 0 | Shard 1 |
|---|---:|---:|
| Tests | 504 | 562 |
| Durée du runner | 501,447 s | 509,606 s |
| Création de la base | 23,201 s | 26,216 s |
| Destruction de la base | 3,726 s | 3,816 s |
| Connexions ouvertes | 99 | 110 |
| Temps cumulé d'ouverture | 0,217 s | 0,242 s |
| Requêtes curseur | 276 241 | 274 002 |
| Temps cumulé des requêtes curseur | 163,649 s | 168,051 s |
| Blocs transactionnels | 30 585 | 30 125 |
| Temps transactionnel inclusif | 855,644 s | 895,276 s |

Les temps transactionnels sont inclusifs et imbriqués : ils ne sont pas additionnables pour calculer le temps mural. Les connexions ne constituent pas le goulot. Les créations de bases restent le coût fixe le plus visible (23 à 26 s), mais les deux suites terminent en environ 8 min 30 s, sous la limite GNU inchangée de 16 min.

Les tests les plus coûteux observés :
- Shard 0 : migration SQLite→SQL Server→retour 67,625 s ; simulation longue 42,639 s ; copie miroir 35,071 s.
- Shard 1 : scénario interagences trois dossiers 49,811 s ; dossier généré/export/import 36,750 s ; relais Internet 28,451 s.

Le profil ciblé de la simulation longue a exécuté le test en 41,901 s ; création DB 23,211 s, destruction 3,578 s, 4 connexions ouvertes en 0,039 s.

Deux exceptions de curseur ont été identifiées et rattachées à des scénarios qui réussissent :
- Shard 0 : `LiaisonComptableTests.test_T13_code_tiers_unique`, contrainte d'unicité volontairement déclenchée.
- Shard 1 : `CloturesJourneeMultiSitesTests.test_siege_et_agences_peuvent_cloturer_le_meme_jour`, conflit de concurrence attendu.
Aucun échec de suite ni timeout 124/137.

### P0.3 — clôture N vers N+1

Les migrations Django ont été appliquées sur les deux bases de test. Les 14 tests de clôture ont réussi en 58,192 s, y compris les soldes, les relations historiques, les reprises après rollback et l'utilisabilité de N+1.

### Recette Windows Transport

Le job Windows Transport a réussi :
- compilation native et vérification de l'absence du code source dans le paquet ;
- démarrage de l'EXE et parcours du garage/export natif ;
- clôture N→N+1 depuis l'EXE ;
- service Windows installé, redémarré, mis à jour, désinstallé et réinstallé ;
- conservation des données après désinstallation ;
- bouton « Copier le code » réellement testé.

Artefacts de recette (identité fictive, expiration 9 décembre 2026) :
- Installateur : https://github.com/piala00/YSFTEST/actions/runs/46903170171/artifacts/15616842937 — 75 274 017 octets, SHA-256 `295ed7d9a15012819773d56a1f6144a809cb53d354b9add2b40bdba9d5dbb8a1`.
- EXE Transport : https://github.com/piala00/YSFTEST/actions/runs/46903170171/artifacts/15617187248 — 56 071 302 octets, SHA-256 `51735942987feaddbad3a72614debc730ab4e9827dcb3128a7e91996bd7000f`.
- Diagnostics installateur : https://github.com/piala00/YSFTEST/actions/runs/46903170171/artifacts/15618501745.

La recette utilise des données et une identité fictive. Elle ne constitue pas une licence de production.

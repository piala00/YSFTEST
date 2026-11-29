# Rééquilibrage SQL Server après CI #1155 — 30 novembre 2026

## Validation de référence

Run complet : https://github.com/piala00/YSFTEST/actions/runs/46316690160 — **9/9 jobs SUCCESS** sur le commit `ee91b5f2d6461d7f380541ad1339cd8997f979e9`.

Les deux runners SQL Server ont terminé sous le délai principal inchangé de 16 minutes :
- shard 0 : **384 tests en 432.680 s** ;
- shard 1 : **507 tests en 710.326 s**.

Le profil SQL isolé de la simulation multi-mois s'exécute ensuite sur le shard 1 : **114.757 s** pour le corps du test, 116.010 s pour `run_suite`. Le délai séparé de profil reste 7 minutes.

## Cause du déséquilibre mesurée

Trois classes entières du shard 1 ont les durées de corps suivantes :
- `apps.core.tests_base_donnees.BaseSQLServerTests.test_sqlite_vers_sqlserver_puis_gestion_et_retour` : **64.155 s** ;
- `apps.core.tests_dossiers_parcours.DossierGenereReelTests.test_generation_rapide_export_import_et_ouverture_meme_adresse` : **37.488 s** ;
- `apps.echanges.tests.ScenarioTroisDossiersTests.test_billets_colis_entre_agences_et_consolidation` : **35.005 s**.

Total mesuré : **136.648 s**. Pour ces trois classes, `setUpClass` et `tearDownClass` ont chacun été mesurés à 0.000 s ; les durées ne masquent donc pas une préparation de classe supplémentaire.

## Correctif publié

Les trois classes passent du shard 1 au shard 0, sans diviser les classes ni modifier leurs tests.

Projection arithmétique à partir du run #1155 :
- shard 0 : 432.680 + 136.648 = **569.328 s** ;
- shard 1 : 710.326 - 136.648 = **573.678 s**.

`SimulationLongueTransactionTests` reste sur le shard 1, car le profil SQL isolé de 114.757 s est également exécuté sur ce shard. Le workflow de profilage n'a donc pas à changer.

## Ressources SQL Server

- Ouvertures de connexion : shard 0 = 98 en 0.295 s ; shard 1 = 100 en 0.318 s.
- Création des bases principales : 24.339 s / 24.972 s.
- Destruction des bases principales : 3.959 s / 3.271 s.
- `DBCC CHECKDB` a trouvé zéro erreur sur les bases de recette inspectées.
- Aucun code 124/137 ni erreur moteur 913 dans les journaux du run #1155.
- Les temps `atomic` sont inclusifs et se chevauchent en cas d'imbrication ; ils ne sont pas additionnés comme temps mural.

Le nombre et la durée d'ouverture des connexions ne sont pas le goulot. La création de base reste visible et mesurée, mais le déséquilibre de suite vient principalement des trois classes déplacées.

## Portée et validation attendue

Aucun test n'est supprimé, ignoré ou raccourci. Aucun délai n'est augmenté. Le délai GNU principal reste :
`timeout --verbose --signal=TERM --kill-after=30s 16m python -u tests_navigateur/sqlserver_test_runner.py`.

La projection devra être confirmée par le prochain run complet sur le nouveau commit. Le test `tests.test_sqlserver_runner_partition` verrouille les trois nouvelles affectations ; les deux shards SQL Server et les neuf jobs CI doivent ensuite réussir.

Aucune fusion, aucun déploiement, aucune donnée réelle.

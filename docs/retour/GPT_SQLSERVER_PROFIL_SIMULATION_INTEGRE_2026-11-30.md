# Profil SQL de simulation intégré à la suite — 30/11/2026

## Constat vérifié dans GitHub Actions #1195

Run : https://github.com/piala00/YSFTEST/actions/runs/46347609965  
Commit testé : `07a2a3ff9044e76832359580c6ef620e2a0cb8c3`  
SQL Server : 2022.

Sur le shard 1, le runner principal a exécuté 508 tests en 470,110 s. Le profil exhaustif de `SimulationLongueTransactionTests` était ensuite rejoué dans une seconde invocation du runner et une seconde base.

Mesures du premier cycle :
- création du test DB : 19,701 s ;
- destruction du test DB : 3,860 s ;
- connexions ouvertes : 99, temps cumulé 0,204 s ;
- transactions atomiques : 38 627 blocs, 1 035,924 s cumulées inclusives (les blocs imbriqués se recouvrent).

Mesures du second cycle de profil :
- création du second test DB : 19,237 s ;
- destruction : 3,249 s ;
- profil de la simulation et signatures SQL produits jusqu'au 2 mars 2026.

Le journal SQL Server a enregistré un 913 (severity 16, state 1) à 03:41:38.86, après le passage en SINGLE_USER du test DB à 03:41:35.01 et avant le démarrage du DB de profil à 03:41:39.81. Le message SQL Server lui-même indique qu'une base peut être en transition. Le run complet est resté vert, le profil a démarré et les contrôles DBCC consultés sur la base de recette restaurée ont trouvé zéro erreur. La cause interne exacte du 913 n'est pas démontrée ; il n'est pas présenté comme une erreur de test corrigée.

## Correction d'ordonnancement

Le profil exhaustif est maintenant activé par `sqlserver_test_runner.py` uniquement pendant le test exact :

`apps.transport.tests.SimulationLongueTransactionTests.test_jusqu_a_une_date_le_dernier_mois_s_arrete_a_ce_jour`.

Le même test produit les marqueurs `[SIM-SQL-ETAPE]` et `[SIM-SQL-SIGNATURE]` au sein de la suite SQL Server complète du shard 1. La seconde invocation et sa seconde base sont supprimées. Le contexte restaure toujours la variable d'environnement après le test.

Le délai principal reste `timeout ... 16m`. Aucun test n'est supprimé, ignoré ou raccourci.

## Validation attendue sur le prochain run

- test unitaire du contexte d'activation/restauration ;
- suite SQL Server shard 1 avec marqueurs de profil dans le journal principal ;
- une seule création/destruction du test DB par invocation ;
- absence de code 124/137 et CI complète verte.

## Canal analytique Mobile Money

Le modèle transport distingue déjà `canal_vente` de `paiement`. L'extension ajoute `MOBILE_MONEY` aux canaux de billets et colis, sans modifier les moyens de règlement existants. Les valeurs `WEB` et `APP` sont libellées comme sous-canaux en ligne. La migration 0024 ne change ni la longueur de colonne (12), ni les valeurs historiques, ni les écritures comptables.

# Destruction des bases de test SQL Server — 29 novembre 2026

## Observation vérifiée dans CI #1135

Run : https://github.com/piala00/YSFTEST/actions/runs/46288604632, commit
`a77d2f59a385c3810f4223edf6ea800a63164591`, neuf jobs réussis.

Le journal du shard 1 termine les 505 tests en 374,803 s. À la fin du job, le journal SQL Server indique successivement :

1. `ALTER DATABASE ... SET SINGLE_USER WITH ROLLBACK IMMEDIATE` sur `test_ERP_ESSAI_SHARD_1` ;
2. mise en file des suppressions MDF/LDF ;
3. erreur moteur 913 : « Could not find database ID 5 » ;
4. arrêt du conteneur SQL Server par le runner GitHub.

Les tests sont terminés avant cette séquence. Ce 913 n'est donc pas un échec de test ni un timeout, mais un message moteur réel observé pendant le teardown. Son lien causal exact doit être confirmé par la CI après correction.

## Cause de concurrence identifiée dans le backend

Source consultée : `mssql-django 2.0.0`, fichier
[mssql/creation.py](https://github.com/microsoft/mssql-django/blob/2.0.0/mssql/creation.py#L71-L85).

Le backend exécute actuellement :

- un premier `cursor.execute(ALTER DATABASE ... SINGLE_USER ...)` ;
- puis un second `cursor.execute(DROP DATABASE ...)`.

Ce sont deux batches T-SQL distincts, même s'ils utilisent le même objet curseur.

La documentation Microsoft de `DROP DATABASE` indique explicitement que, pour SQL Server, `ALTER DATABASE ... SINGLE_USER` et `DROP DATABASE` doivent être exécutés dans le même batch afin d'éviter qu'une autre connexion prenne la session unique entre les deux instructions :
https://learn.microsoft.com/en-us/sql/t-sql/statements/drop-database-transact-sql?view=sql-server-ver22

## Correctif appliqué au runner de tests uniquement

Le runner remplace `DatabaseCreation._destroy_test_db` pour envoyer un seul appel `cursor.execute` contenant :

```sql
ALTER DATABASE [base_de_test] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
DROP DATABASE [base_de_test];
```

Le chemin Azure SQL conserve uniquement `DROP DATABASE`, car `SINGLE_USER` n'y est pas pris en charge.

Le patch ne touche pas le code applicatif ni les bases métier. Le workflow exige désormais le marqueur
`[SQL-DB-DROP-BATCH] backend=mssql-django same_batch=1` pour prouver que le patch a bien été activé.

Deux tests unitaires couvrent le batch unique et le chemin Azure.

## Rééquilibrage des shards

Les mesures réelles #1135 remplacent la projection de #1131 :

- shard 0 : 386 tests, 457,990 s ;
- shard 1 : 505 tests, 374,803 s.

Les tests `DossierGenereReelTests` (28,190 s) et `EcranRepriseTests` (15,526 s) sont remis au shard 1. Sur les durées mesurées, la projection devient 414,274 s / 418,519 s. Cette projection n'est pas présentée comme un résultat : elle doit être confirmée par les prochains journaux.

Le délai GNU de 16 minutes reste inchangé. Aucun test n'est supprimé ou ignoré.
Aucune fusion, aucun déploiement, aucune donnée réelle.

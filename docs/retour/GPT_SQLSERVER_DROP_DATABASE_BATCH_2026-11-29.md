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

Le patch ne touche pas le code applicatif ni les bases métier. Le runner émet le marqueur
`[SQL-DB-DROP-BATCH] backend=mssql-django same_batch=1` pour prouver que le patch a bien été activé. Le workflow archive les journaux ; ce marqueur n'est pas une condition de succès indépendante.

Deux tests unitaires couvrent le batch unique et le chemin Azure.

## Rééquilibrage des shards

Les mesures réelles #1135 remplacent la projection de #1131 :

- shard 0 : 386 tests, 457,990 s ;
- shard 1 : 505 tests, 374,803 s.

Les tests `DossierGenereReelTests` (28,190 s) et `EcranRepriseTests` (15,526 s) sont remis au shard 1. Sur les durées mesurées, la projection devient 414,274 s / 418,519 s. Cette projection n'est pas présentée comme un résultat : elle doit être confirmée par les prochains journaux.

Le délai GNU de 16 minutes reste inchangé. Aucun test n'est supprimé ou ignoré.
Aucune fusion, aucun déploiement, aucune donnée réelle.


## Validation réelle — CI #1141 (29/11/2026)

Run : https://github.com/piala00/YSFTEST/actions/runs/46297444062, commit
`bc6bf1dc6946052cb07726b2914a705039703817`. Les neuf jobs terminent avec
`success`.

### SQL Server 2022

- Shard 0 : 382 tests en **448,495 s** ; création de la base 20,534 s ;
  teardown 3,798 s ; le profil isolé de simulation 61 jours exécute 1 test
  en 98,448 s dans une étape distincte.
- Shard 1 : 509 tests en **615,138 s** ; création de la base 25,044 s ;
  teardown 3,464 s.
- Dans les deux jobs, le marqueur `[SQL-DB-DROP-BATCH]` est présent.
- Aucun message moteur 913 (« Could not find database ID ») dans les journaux
  SQL Server #1141 après le passage au batch unique.
- Aucun code 124 ou 137 ; le délai principal reste 16 minutes.

### Rééquilibrage mesuré pour la prochaine exécution

Le shard 1 contient un test de `BaseSQLServerTests` à 64,596 s et la classe
`EcranRepriseTests` (3 tests, fixture comprise) à 19,943 s. Le shard 0 a
terminé en 448,495 s et le shard 1 en 615,138 s.

Le déplacement de ces deux classes indivisibles du shard 1 vers le shard 0
donne, sur les durées observées, une projection de **532,997 s / 530,636 s**.
`DossierGenereReelTests` reste au shard 1 (37,308 s). Cette projection sera
confirmée ou corrigée par le prochain run ; elle n'est pas présentée comme
une mesure déjà obtenue.

### Installateur Transport issu de #1141

Artefact : https://github.com/piala00/YSFTEST/actions/runs/46297444062/artifacts/15324374057

EXE extrait et contrôlé : 71 008 607 octets, PE32 Windows GUI, Intel i386.
SHA-256 EXE : `494455309443c1f7c109c275e8ccbbd62d6da5528d6fdea2dc777a5918ec84f9`.

Le ZIP d'artefact téléchargé fait 70 466 483 octets ; son SHA-256 local est
`aa7eff8aae02d2ad66ef8cb196a86d4cc50aca46f09a2e63ab94f5616a7916e9`.

La CI #1141 valide également le cycle Windows Transport : compilation native,
démarrage, clôture N→N+1, installation du service, redémarrage, mise à jour,
désinstallation et conservation des données fictives.

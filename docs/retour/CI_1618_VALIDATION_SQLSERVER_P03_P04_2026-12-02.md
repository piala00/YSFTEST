# Validation ERP Transport — CI #1618 — 2 décembre 2026

## Preuve de validation du HEAD de la branche cible

- Dépôt : `piala00/YSFTEST`
- Branche : `ccr-5592a371-fusjt2`
- HEAD : `eb44807845c6649217aef8ef3feba03e59316d9d`
- Workflow : Contrôle #1618
- Run : https://github.com/piala00/YSFTEST/actions/runs/46971378148
- Conclusion : 9 jobs sur 9 en succès.
- PR de validation : #42, toujours ouverte ; aucune fusion ni aucun déploiement.

## Jobs confirmés

Les neuf jobs terminés avec la conclusion `success` :
- tests-linux ;
- tests-sqlserver (0) ;
- tests-sqlserver (1) ;
- windows (transport) ;
- windows (commerce) ;
- activation-compilee ;
- simulation-volume ;
- licences-deux-modules ;
- guichet-navigateur.

Les jobs SQL Server comprennent les étapes d'attente du serveur, de répartition, d'exécution du runner instrumenté et d'archivage des diagnostics. Le profil SQL ciblé de simulation a également réussi sur le shard 0.

## SQL Server 2022 — mesures du run #1618

### Suite principale

| Mesure | Shard 0 | Shard 1 |
|---|---:|---:|
| Tests chronométrés | 562 | 514 |
| Durée de la suite | 581,538 s | 507,930 s |
| Création de base de test | 27,656 s | 26,939 s |
| Destruction de base | 3,683 s | 3,780 s |
| Connexions ouvertes (alias default) | 110 | 99 |
| Temps cumulé de connexion | 0,290 s | 0,212 s |
| Exécutions SQL | 274 006 | 276 241 |
| Temps cumulé cursor_execute | 192,388 s | 173,816 s |
| Scopes atomic (comptage) | 30 126 | 30 585 |

Les scopes atomic sont imbriqués : leur durée cumulée est inclusive et ne doit pas être assimilée au temps mural.

### Tests les plus lents observés

Shard 0 :
- scénario trois dossiers, billets/colis et consolidation : 56,158 s ;
- génération/export/import/ouverture de dossier : 41,934 s ;
- synchronisation par relais : 31,315 s ;
- premier démarrage et administration : 21,979 s ;
- port dû après transvasement et frais : 18,551 s ;
- reprise Sage réservée administrateur : 15,678 s ;
- navigation reporting : 15,000 s.

Shard 1 :
- migration SQLite → SQL Server → gestion → retour : 62,686 s ;
- simulation longue jusqu'à une date partielle : 46,632 s ;
- copie miroir complète puis refus d'une base étrangère : 31,187 s ;
- demandes de correction : 21,642 s ;
- repli SQLite lorsque SQL Server est indisponible : 21,642 s ;
- simulation de deux mois sur deux exercices : 17,406 s.

### Profil ciblé de simulation longue

Le job shard 0 a aussi exécuté le profil ciblé du test `SimulationLongueTransactionTests.test_jusqu_a_une_date_le_dernier_mois_s_arrete_a_ce_jour` :
- corps du test : 45,228 s ;
- 34 603 exécutions SQL ;
- temps cursor_execute : 18,972 s ;
- 4 440 scopes atomic ;
- temps atomic inclusif : 119,796 s ;
- connexions ouvertes : 2, temps cumulé 0,011 s ;
- création de base : 22,683 s ; destruction : 3,611 s.

Le différentiel entre le temps du test et le temps SQL direct indique que l'analyse doit aussi porter sur le travail Python/ORM et les commits/transactions. Les scopes imbriqués ne peuvent pas être additionnés pour produire un temps mural.

### Diagnostic

- Les connexions ne sont pas le goulot : 0,212 à 0,290 seconde cumulée pour 99 à 110 ouvertures sur l'alias applicatif.
- Création de base : environ 27 secondes ; destruction : environ 3,7 secondes.
- Les scénarios métier multi-dossiers, la migration entre moteurs, la simulation et les plans analytiques dominent les durées.
- Le runner émet déjà les durées par test, le corps, les fixtures, les opérations SQL, les connexions, les transactions, les erreurs et les contextes d'exception.
- Le délai GNU reste strictement à 16 minutes. Aucun test n'a été supprimé ou ignoré pour obtenir ce résultat.

## P0.3 — clôture annuelle N vers N+1

Le job Linux #1618 a exécuté les 14 tests de clôture sur deux bases réellement migrées par Django ; l'étape est passée. Les scénarios vérifient les référentiels, gares et relations, comptes, journaux, tiers, véhicules, utilisateurs, écritures, soldes d'ouverture équilibrés, liens historiques et transactions/rollback.

Le job Windows Transport a également réussi la recette de clôture depuis l'exécutable natif, avec redémarrage sur N+1.

## Installateurs et artefacts Windows

Les deux jobs Windows ont réussi la compilation native et les étapes de fabrication Inno Setup. Pour Transport, les étapes de recette du wizard, du clic réel « Copier le code », du service Windows, de l'installation, de la mise à jour et de la désinstallation ont réussi.

Artefacts issus de cette exécution (conservés jusqu'au 9 décembre 2026) :
- Installateur Transport : https://github.com/piala00/YSFTEST/actions/runs/46971378148/artifacts/15655519988
- Installateur Commerce : https://github.com/piala00/YSFTEST/actions/runs/46971378148/artifacts/15655354062
- Diagnostics SQL Server shard 1 : https://github.com/piala00/YSFTEST/actions/runs/46971378148/artifacts/15656091344
- Diagnostics installateur Transport : https://github.com/piala00/YSFTEST/actions/runs/46971378148/artifacts/15656161778

Ces paquets sont des artefacts de recette à identité fictive, pas des distributions signées de production.

## Suite technique

1. Conserver cette CI #1618 comme référence verte du HEAD.
2. Profiler séparément Python/ORM, SQL et commits dans la simulation longue ; ne pas interpréter la somme inclusive des transactions comme du temps mural.
3. Réduire les requêtes répétitives dans les scénarios inter-dossiers et reporting seulement après identification d'un motif N+1 reproductible.
4. Poursuivre P0.4 : rapprochement des soldes Sage 2/28/29 et 68/69/79 avec le grand livre, puis mapping explicite et validation des contreparties avant toute écriture.
5. Ne pas activer l'import comptable tant que le mapping n'est pas validé et les soldes rapprochés.

**Aucune fusion, aucun déploiement et aucune écriture dans une base Sage réelle.**

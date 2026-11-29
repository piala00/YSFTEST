# Optimisation de la simulation multi-mois SQL Server — CI #1006

- Dépôt : `piala00/YSFTEST`
- Branche : `ccr-5592a371-fusjt2`
- Commit de mesure : `ccf2130e0de0737223cebc75e4c181c7714c7ffa`
- Run : https://github.com/piala00/YSFTEST/actions/runs/46205708196

## Mesures observées

| Indicateur | Shard 0 | Shard 1 |
|---|---:|---:|
| Tests | 349 | 506 |
| Durée | 385,761 s | 445,507 s |
| Création base | 13,076 s | 15,818 s |
| Destruction base | 3,655 s | 3,527 s |
| Connexions ouvertes (cumul) | 0,179 s | 0,183 s |
| Connexions fermées (cumul) | 0,028 s | 0,028 s |

Le test de simulation de 61 jours prend 103,679 s dans la suite SQL Server et 121,842 s en profil isolé.

Le profil isolé compte 13 903 entrées `atomic`, 13 900 savepoints et 115 930 exécutions de curseur. Les connexions ne sont pas le goulot. Les signatures SQL les plus fréquentes sont `SELECT @@TRANCOUNT` (13 435 appels, 4,333 s) et les insertions de journal d'événements (4 265 appels, 4,596 s).

## Cause et correction proposée

Django documente que `TestCase` enveloppe les tests dans des transactions atomiques ; les blocs `atomic()` imbriqués créent alors des savepoints. Le scénario de 61 jours testait ainsi les transactions métier à l'intérieur d'une transaction artificielle couvrant toute la simulation.

Le test long est déplacé dans `SimulationLongueTransactionTests(TransactionTestCase)`. Les opérations métier conservent leurs propres transactions et commits ; la base est vidée après ce test. Les deux petits tests de la classe initiale restent en `TestCase`.

La nouvelle classe est explicitement affectée au shard 0 et le profil SQL ciblé utilise désormais son label. Le délai principal de 16 minutes n'est pas modifié.

Références Django :
- https://docs.djangoproject.com/en/6.0/topics/testing/tools/
- https://docs.djangoproject.com/en/6.0/topics/db/transactions/

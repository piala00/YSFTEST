# Diagnostic CI SQL Server et reprise des cessions Sage — 2 décembre 2026

## Périmètre

- Branche de livraison : `ccr-5592a371-fusjt2`
- CI de référence avant ce lot : [Contrôle #1553](https://github.com/piala00/YSFTEST/actions/runs/46860171356)
- Commit testé par cette référence : `a0f1a36309455fa3d337e71201cd9cf369b9a664`
- Résultat de référence : 9/9 jobs réussis.
- Correctif cessions et déclencheur push : `a015e76bcab2f8b18f614d48a5109dc462c5c5d0`
- Correctif du test de garde SQL : `628103a60cffc5138289a9fdec17e8558e510b82`

Ce document distingue les preuves de la CI #1553 des validations encore attendues sur les nouveaux commits.

## 1. Diagnostic du timeout initial #381

Le runner historique terminait avec le code 124 sous :

```bash
timeout --verbose --signal=TERM --kill-after=30s 16m \
  python -u tests_navigateur/sqlserver_test_runner.py
```

Le diagnostic consolidé montre un dépassement du budget mural de la suite séquentielle : le serveur SQL était démarré, les tests progressaient et le processus atteignait les derniers cas lorsque le budget de 16 minutes expirait. Ce n'était pas une preuve de panne au démarrage du moteur.

Les correctifs de planification déjà présents dans la branche :
- répartissent les classes de tests sur deux shards stables ;
- gardent une classe et ses fixtures indivisibles ;
- regroupent les prétests SQL Server sur une base de test commune ;
- instrumentent les durées de chaque test, le corps du test, les fixtures, les transactions, les connexions, les requêtes et le cycle de vie des bases ;
- conservent le délai GNU de 16 minutes, sans test ignoré.

## 2. Mesures réelles de la CI #1553

### Shard SQL Server 0

- 496 tests chronométrés dans la suite principale.
- Test le plus long : simulation longue, 49,890 s.
- Autres cas les plus coûteux : changement de moteur 37,696 s ; copie miroir 36,610 s ; retour sur SQLite après indisponibilité SQL Server 22,730 s.
- Création de la base de test : 27,976 s.
- Destruction : 3,707 s.
- Connexions : 99 ouvertures, 0,265 s cumulées.
- Requêtes : 276 241 exécutions, 201,326 s cumulées.
- Transactions : 30 585 blocs atomic mesurés ; les durées sont inclusives et ne doivent pas être additionnées comme un temps mural.

Le profil séparé de simulation a chronométré un test à 49,635 s.

### Shard SQL Server 1

- 560 tests exécutés en 556,080 s.
- Test le plus long : migration SQLite → SQL Server → gestion → retour, 68,486 s.
- Autres cas les plus coûteux : génération/export/import d'un dossier 37,570 s ; scénario interagences trois dossiers 32,903 s ; synchronisation par relais 27,342 s.
- Création de la base de test : 26,816 s.
- Destruction : 5,070 s.
- Connexions : 110 ouvertures, 0,235 s cumulées.
- Requêtes : 274 006 exécutions, 168,924 s cumulées.
- Transactions : 30 126 blocs atomic mesurés ; les durées sont inclusives.

### Conclusion

Les connexions sont rapides par rapport aux coûts des scénarios et des requêtes. Les créations/destructions de bases coûtent environ 27 s et 4–5 s par suite, mais ne constituent pas à elles seules l'explication du timeout initial. Les principaux postes sont les scénarios métier lourds, les migrations/changements de moteur et le volume SQL.

La CI #1553 a terminé avec 9/9 jobs réussis. La limite de 16 minutes est restée inchangée.

## 3. P0.3 — clôture N vers N+1

Le job Linux de la CI #1553 a exécuté `tests.test_cloture_django_migree` sur deux bases réellement migrées par Django :

- 14 tests ;
- 94,380 s ;
- résultat : OK.

Les cas couvrent migrations réelles, soldes d'ouverture, équilibrage, écritures analytiques, clôtures successives, chargement ORM, rollback et reprise transactionnelle.

## 4. P0.4 — cessions Sage

Le contrat `27_cessions.csv` préserve désormais les champs Sage de cession, notamment :
- `CE_Quantite` (réel double, quantité cédée) ;
- `CE_NatCess` (domaine 0 à 9) ;
- `CE_ValCess`, `CE_Vnc`, `CE_AmoEco` ;
- `CE_ValueCT`, `CE_ValueLT`, `CE_TVA`, `CE_TVAReversee` ;
- `CE_Regime`, `CE_Reprise`, `CE_Cloture`, `CE_MajCpta`.

Les quantités fractionnaires sont conservées comme décimales et ne sont jamais additionnées aux montants FCFA. Les synthèses séparent nature de cession et statut de mise en comptabilité.

Le pré-contrôle ne rapproche pas `CE_No` d'un `EC_No` : le premier est le compteur de `F_CESSION`, le second identifie une écriture comptable. Aucun lien individuel n'est inventé et aucune écriture n'est créée.

### Garde de schéma SQL

Le SELECT de `F_CESSION` utilise 20 champs `CE_*`. Le bloc préalable vérifie maintenant chacun de ces champs par `COL_LENGTH`, y compris les colonnes déjà sélectionnées mais précédemment absentes du contrôle (`CE_Regle`, `CE_Taux`, `CE_Commentaire`, `CE_AmoResidu`, `CE_AmoEcolFRS`).

Un test de contrat extrait les colonnes du SELECT et exige la présence d'une garde `COL_LENGTH` pour chacune.

## 5. Références

- Sage 100, structure de `F_CESSION`, champs `CE_Quantite`, `CE_NatCess`, `CE_ValCess` : https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=349
- Sage 100, champs de plus-value, TVA reversée, VNC, amortissements et régimes : https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=352
- CI de référence #1553 : https://github.com/piala00/YSFTEST/actions/runs/46860171356

## 6. Validation restante

La CI #1553 valide le parent `a0f1a363`, pas les commits `a015e76` et `628103a`. La CI complète doit donc être relancée et ses logs vérifiés avant de déclarer les nouveaux tests cessions et le nouveau test de garde réussis.

## 7. Non-régression trouvée par la CI #1603

La CI #1603 a exécuté le nouveau test de contrat et a correctement échoué : le SELECT utilise aussi `CE_Date`, qui n'était pas encore dans la liste des gardes `COL_LENGTH`. Le test a ainsi révélé une omission réelle au lieu de laisser passer un schéma incomplet.

Correctif publié dans `3ac0c538126b25e137b6e63b901a5ab54417a5fe` : ajout de `COL_LENGTH('dbo.F_CESSION', 'CE_Date')`. La suite complète doit être relancée sur le nouveau HEAD ; le résultat de #1603 reste un échec attendu du commit précédent `2ee66b4`, pas une validation du correctif.

## 8. Déclenchement de validation

La branche `ccr-5592a371-fusjt2` est déjà la tête de la PR brouillon #42 vers `main`. Le déclencheur push spécifique à cette branche a été retiré afin d'éviter deux suites SQL Server concurrentes (push + pull_request) sur le même SHA. La validation complète passe par la PR #42 ; elle reste ouverte en brouillon et ne sera pas fusionnée dans ce chantier.


## Rééquilibrage mesuré après la CI #1609

La CI #1609 (2 décembre 2026, HEAD `8c9021ae781682e921c450415fe84633a7492164`) a mesuré :

- shard 0 : 500 tests en 528,861 s ;
- shard 1 : 560 tests en 650,276 s ;
- `apps.core.tests_base_donnees.BaseSQLServerTests.test_sqlite_vers_sqlserver_puis_gestion_et_retour` : 73,765 s sur le shard 1.

Le scénario de migration SQL Server reste indivisible avec ses fixtures. Son transfert vers le shard 0 projette environ 602,626 s pour le shard 0 et 576,511 s pour le shard 1, soit un écart nettement réduit. La commande GNU conserve strictement la limite de 16 minutes : aucun test n'est supprimé, ignoré ou raccourci.

La CI #1609 a aussi confirmé la création de la base en 28,702 s, sa destruction en 3,745 s, 110 ouvertures de connexion pour 0,301 s cumulées et 273 995 exécutions SQL en 194,854 s sur le shard 1. Les connexions ne constituent donc pas le goulot principal.

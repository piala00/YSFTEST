# Reprise ERP Transport — vérification du HEAD cible — 3 décembre 2026

## Référence Git vérifiée
- Dépôt : piala00/YSFTEST
- Branche : ccr-5592a371-fusjt2
- HEAD observé : 651da356cd9f37aaebfd9de2c67ff41ce983117e
- Parent : 96b1c998a32aea2442c74c0cb4add83ded40557e
- Aucun déplacement de ref, rebase, fusion ou déploiement effectué.

## GitHub Actions du HEAD 651da356
- Contrôle #1620 : https://github.com/piala00/YSFTEST/actions/runs/46993187877
- Conclusion observée via l'API GitHub : success.
- 9 jobs terminés en success : tests-linux, guichet-navigateur, licences-deux-modules, simulation-volume, Windows Transport, SQL Server shard 0, activation-compilee, SQL Server shard 1, Windows Commerce.
- Clôture SQLite #337 : https://github.com/piala00/YSFTEST/actions/runs/46993187921
- Job sqlite-annual-close : success.
- Les deux exécutions sont associées au SHA exact 651da356... et à la branche cible.

## SQL Server : instrumentation existante confirmée dans le code
Le fichier tests_navigateur/sqlserver_test_runner.py contient déjà :
- chronométrage individuel des TestCase.run ;
- seuil de lenteur configurable via SQL_TEST_SLOW_SECONDS ;
- dump de pile périodique via faulthandler ;
- instrumentation du cycle de vie des bases ;
- métriques des connexions, fermetures et scopes transactionnels ;
- partitionnement des suites SQL Server.

Le runner conserve la limite de 16 minutes. Ne pas la relever comme substitut à une optimisation. Le prochain diagnostic doit comparer, pour les scénarios interagences, import/génération, migration inter-moteurs et simulation, le temps Python hors SQL, les requêtes ORM, les transactions imbriquées et les créations/destructions de bases.

## Reprise Sage : frontière fonctionnelle vérifiée
Les fichiers apps/garage/reprise_sage_import.py, reprise_sage_mapping.py et reprise_sage_mae.py ont été lus sur la branche cible.
- L'import transactionnel actuel porte sur les fiches d'immobilisations et leurs instantanés/liens historiques.
- Le mapping des comptes est un contrôle en lecture seule.
- Les exports .IMO/.MAE sont contrôlés et rapprochés avant import des fiches.
- L'import comptable et les écritures historiques ne sont pas activés.
- Les fonctions de comptabilisation des dotations, ajustements et cessions restent bloquées tant que le rapprochement des soldes n'est pas réalisé.

Cette séparation est conservée : un mapping de comptes ne prouve pas l'exhaustivité des contreparties ni l'équilibre des pièces.

## Prochaine tranche de développement métier
1. Construire le rapprochement des soldes d'ouverture par compte et date d'arrêt, en distinguant débit et crédit.
2. Vérifier les journaux et les pièces complètes ; refuser toute écriture dont la contrepartie est absente des exports.
3. Générer un lot d'ouverture prévisualisable et traçable par empreintes .IMO/.MAE et version du mapping.
4. Ajouter l'import comptable atomique, idempotent et réversible, après validation explicite.
5. Tester les écarts, doublons, interruptions, comptes inactifs, périodes clôturées et reprise sur SQL Server réellement migré.
6. Optimiser les scénarios SQL les plus coûteux sans réduire la couverture ni augmenter le timeout.

## Limites de cette publication
Cette note ne constitue pas une implémentation du moteur comptable. Aucun nouvel import comptable n'est autorisé par cette publication. Aucune base Sage réelle n'a été modifiée.

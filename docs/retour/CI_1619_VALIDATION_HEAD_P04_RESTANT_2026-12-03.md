# Validation de reprise — CI #1619 et état P0.4 — 3 décembre 2026

## Référence vérifiée

- Dépôt : `piala00/YSFTEST`
- Branche : `ccr-5592a371-fusjt2`
- Commit testé : `96b1c998a32aea2442c74c0cb4add83ded40557e`
- Workflow Contrôle : [run #1619](https://github.com/piala00/YSFTEST/actions/runs/46982227602)
- Conclusion : 9 jobs sur 9 en succès.
- Workflow de clôture SQLite : [run #336](https://github.com/piala00/YSFTEST/actions/runs/46982227733), succès.

## Jobs Contrôle #1619

Tous les jobs du dernier essai ont une conclusion `success` :
- tests-linux ;
- tests-sqlserver (0) ;
- tests-sqlserver (1) ;
- windows (transport) ;
- windows (commerce) ;
- activation-compilee ;
- simulation-volume ;
- licences-deux-modules ;
- guichet-navigateur.

Cette exécution est associée au SHA exact `96b1c99...`, contrairement aux validations parentes précédentes. Le commit documentaire est donc lui aussi couvert par une CI complète verte.

## Revue du flux P0.4 — constat du code

La revue des modules `apps/garage/reprise_sage_import.py`, `reprise_sage_mapping.py`, `reprise_sage_mae.py` et de leurs tests confirme le périmètre effectivement livré :

1. Contrôle .IMO/.MAE et empreintes SHA-256 fraîches.
2. Rapprochement des comptes sources .IMO avec les comptes et mouvements .MAE.
3. Mapping manuel des classes 2/28/29 et 68/69/79, avec rôles SYSCOHADA distincts pour 691/697, 791/797, 798 et 799.
4. Import transactionnel idempotent des fiches d'immobilisations, liens historiques et instantanés sources.
5. Contrôle des rattachements, lots incrémentaux, conflits de modifications et véhicules.
6. Aucune écriture comptable ni dotation historique n'est générée par cet import.

## Blocage métier restant — ne pas lever prématurément

Le code garde explicitement `import_comptable_autorise = False`. Les soldes d'ouverture 2/28/29, les contreparties complètes et le rapprochement avec le grand livre ne sont pas encore matérialisés par une chaîne d'import comptable transactionnelle. Les tests vérifient que les écritures, dotations, cessions et calculs d'amortissement restent bloqués tant que le rapprochement d'ouverture n'est pas réalisé.

Il serait incorrect d'activer cette autorisation en se fondant seulement sur la validité du mapping : le mapping prouve la correspondance des comptes, pas l'équilibre des écritures ni l'exhaustivité des contreparties.

## Prochaine tranche de code

- Construire un rapprochement explicite des soldes d'ouverture Sage/ERP par compte, journal, date d'arrêt et sens débit/crédit.
- Vérifier l'équilibre global et par pièce à partir des écritures complètes, sans déduire les contreparties absentes des exports partiels 2/28/29 ou 68/69/79.
- Produire un lot d'ouverture prévisualisable, traçable par empreinte des exports .IMO/.MAE et du mapping approuvé.
- Implémenter l'import en transaction atomique avec clé d'idempotence, liens vers chaque écriture source et rollback complet.
- Ajouter tests de doublon, reprise après interruption, écart de solde, compte inactif, période clôturée et coexistence des éditions Windows/SQL Server.
- Ne lever le blocage comptable qu'après réussite de ces tests sur base réellement migrée.

## SQL Server / timeout

Le workflow #1619 confirme le succès des deux shards SQL Server avec le runner instrumenté et sa limite GNU de 16 minutes inchangée. Les métriques détaillées de durée par test, SQL, connexions, création/destruction de bases et scopes transactionnels sont conservées dans les artefacts de diagnostic du workflow. Aucune augmentation du timeout ni suppression de test n'est utilisée comme correction.

## Périmètre de publication

Cette publication est documentaire et ne change aucune règle métier. Aucune fusion, aucun déploiement et aucune écriture dans une base Sage réelle.

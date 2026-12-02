# Pré-contrôle des immobilisations Sage 100 (.IMO + .MAE)

Date : 1 décembre 2026  
Périmètre : prévisualisation en lecture seule ; aucun import ni aucune écriture comptable.

## Objectif

Le pré-contrôle .IMO vérifie le parc immobilisé (fiches, familles, lieux, plans, dotations, cessions, historiques et ventilations). Le pré-contrôle .MAE vérifie ensuite que les comptes, journaux et sections analytiques référencés existent dans le plan comptable et le plan analytique de la comptabilité.

Cette étape prépare le rapprochement des comptes SYSCOHADA de classes 2 et 28. Elle ne crée pas d'immobilisation, de dotation, de mouvement ni d'écriture d'ouverture dans l'ERP.

## Référence et compatibilité

Le script SQL utilise les champs documentés dans Sage 100 V8.00 (manuel de structure publié en 2021) et Sage 100 V12.10 (manuel actualisé en janvier 2026). Les champs EC_NoLink, EC_Sens, EC_Montant, EC_CType et EC_ANType sont conservés pour la traçabilité des écritures et reports à nouveau.

- V8.00 et V12.10 : références documentaires des champs utilisés.
- V9/V11 : le premier résultat INFORMATION_SCHEMA.COLUMNS expose le schéma installé, puis COL_LENGTH vérifie chaque colonne requise. Si une colonne manque, le script s'arrête avant les exports. Ce garde-fou vérifie la présence des colonnes, pas l'équivalence fonctionnelle de toutes les versions ; il faut encore contrôler le résultat sur une copie de la base avant tout usage opérationnel.
- Aucun test n'a été réalisé sur une base Sage réelle pendant cette session ; les tests automatisés utilisent des CSV synthétiques.

Documentation officielle :
- [Sage 100 — Structure des fichiers V8.00](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=221108170917057) — document Sage publié en 2021, utilisé pour vérifier les domaines des champs de comptes, journaux, analytique et écritures.
- [Sage 100 — Structure des bases V12.10](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937) — actualisation janvier 2026.
- [Sage 100 — structure de F_ECRITUREC et sens débit/crédit](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=102).
- [Sage 100 — structure de F_COMPTEG et F_JOURNAUX](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=39).
- [Sage 100 — sections et répartitions analytiques](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=49).
- [Sage 100 — F_JMOUV : périodes, clôture, impression et unicité (actualisation 2026)](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=104).
- [Sage 100 — F_ECRITUREA : écritures analytiques, clé et domaines (V12.10, 2026)](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=109).
- [Sage 100 — jointures F_ECRITUREA vers F_ECRITUREC et F_COMPTEA (V12.10, 2026)](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=407).

## Export .MAE

Fichier : apps/garage/export_sage100_comptabilite_lecture_seule.sql

Le script fournit neuf jeux de résultats à exporter dans des CSV distincts :

| Fichier | Contenu |
|---|---|
| 01_colonnes_mae.csv | Schéma réellement installé |
| 02_comptes_generaux.csv | Plan comptable, type et nature |
| 03_journaux.csv | Journaux et compte de trésorerie éventuel |
| 04_sections_analytiques.csv | Sections, avec numéro de plan |
| 05_repartitions_analytiques.csv | Répartition des comptes vers les sections |
| 06_mouvements_comptes_2_28.csv | Écritures détaillées des comptes commençant par 2 |
| 07_soldes_comptes_2_28.csv | Débits, crédits et solde net par compte et type de centralisation |
| 08_mouvements_journaux.csv | État de clôture des périodes par journal |
| 09_mouvements_analytiques.csv | Imputations analytiques des écritures des comptes de classe 2, reliées par EC_No |

La variable @DateArret est initialisée à NULL (toutes les écritures disponibles). Pour borner l'export, remplacer NULL par une date, par exemple '2026-12-31'.

Les écritures normales (EC_CType=0) et centralisées (EC_CType=1) restent séparées. Le script conserve EC_NoLink et EC_ANType. Un lien vers une écriture d'un exercice précédent peut légitimement pointer hors du jeu CSV exporté ; il n'est donc pas rejeté au seul motif que sa cible n'est pas dans ce dossier.

Le détail exporté est limité aux comptes de classe 2. Il ne permet donc pas de vérifier l'équilibre débit/crédit de chaque pièce complète : cette vérification exige l'export de toutes les lignes de tous les comptes du journal concerné.

## Commandes de prévisualisation

1. Exporter les 32 jeux CSV de la base .IMO avec export_sage100_immobilisations_lecture_seule.sql, puis lancer :

    python manage.py previsualiser_reprise_sage_immobilisations "D:\Exports\IMO" --rapport "D:\Exports\rapport_imo.json"

2. Exécuter le script .MAE dans la base comptable, exporter les neuf résultats dans D:\Exports\MAE, puis lancer :

    python manage.py previsualiser_reprise_sage_comptabilite "D:\Exports\MAE" --rapport-immobilisations "D:\Exports\rapport_imo.json" --rapport "D:\Exports\rapport_mae.json" --mapping "D:\Exports\mapping_comptes.csv"

Les options --rapport et --mapping sont facultatives. Le modèle de mapping laisse compte_erp_cible et role_comptable_a_valider vides : aucune correspondance SYSCOHADA n'est inventée.

## Contrôles effectués

- Unicité des comptes, journaux, couples plan/section et mouvements EC_No.
- Le compte de valeur d'immobilisation de famille est `FA_AEImmo`, distinct de `FA_Compte01` (amortissement économique) et `FA_Compte02` (dotation économique). Sage indique que les valeurs de famille sont reprises par défaut dans la fiche immobilisation, où elles peuvent être modifiées. En conséquence, `IM_CptImmo` reste la source effective par bien ; si ce champ est vide, `FA_AEImmo` est affiché comme candidat séparé à confirmer, jamais affecté automatiquement. Les candidats sont rapprochés séparément des soldes .MAE.
- Existence des comptes et journaux utilisés par les mouvements.
- Existence de chaque couple (JO_Num, JM_Date) des écritures dans 08_mouvements_journaux.csv / F_JMOUV ; JM_Date doit être le premier jour du mois.
- Validation des domaines JM_Cloture (0 à 2) et JM_Impression (0 à 2), ainsi que de l'unicité du couple journal/période.
- Refus d'une écriture imputée à un compte de type Total.
- Validation de EC_Sens, EC_CType, EC_ANType, du mois et du jour comptable.
- Existence des comptes et sections analytiques de l'export .IMO.
- Correspondance analytique par couple (N_Analytique, CA_Num) quand le rapport .IMO contient ce numéro de plan ; les anciens rapports ne contenant que CA_Num restent acceptés mais les homonymes sont signalés comme ambigus.
- Recalcul des débits, crédits et soldes depuis le détail, puis comparaison avec le jeu de synthèse SQL. Une tolérance d'un centime est utilisée pour absorber les écarts de représentation des montants flottants Sage, sans masquer un écart d'un franc.
- Comptage des écritures d'à-nouveaux et conservation des liens EC_NoLink.
- Contrôle de F_ECRITUREA : rattachement à une écriture de classe 2 par EC_No, cohérence du compte/journal/période, unicité (EC_No, N_Analytique, EA_Ligne), plan 1 à 10, EA_Ligne positif et section CA_Type=0 existante.
- Synthèse des imputations par plan (lignes, sections, montants et quantités) et mesure des écritures sans analytique ; leur absence n'est pas bloquante sans obligation analytique confirmée pour le compte.
- Les montants EA_Montant sont rapportés par plan sans imposer une égalité automatique à EC_Montant : la règle de répartition doit être confirmée selon le paramétrage Sage du dossier.

Le rapprochement de la valeur brute d'acquisition .IMO avec le solde net du grand livre .MAE est présenté comme un écart indicatif à expliquer, pas comme une égalité obligatoire : les cessions, amortissements, dépréciations, virements de poste et autres mouvements interviennent entre ces deux valeurs.

## État et prochaine étape

Le contrôle renvoie toujours import_erp_autorise = false. Il ne s'agit pas encore d'un importateur. Les écritures analytiques de classe 2 sont désormais exportées et contrôlées par leur clé réelle ; aucune ventilation n'est générée ou recalculée par l'ERP.

Avant de développer l'import transactionnel, il faut obtenir les vrais exports .IMO et .MAE de la société, valider les correspondances compte par compte et plan par plan, rapprocher les soldes 2/28 à la date de bascule, et approuver les écarts. L'import futur devra être idempotent, conserver les identifiants historiques et être testé avec rollback complet.


## Compte de valeur : fiche immobilisation et valeur par défaut de famille

La documentation Sage 100 V12.10 (actualisée en janvier 2026) décrit FA_AEImmo comme le compte d'immobilisation économique de la famille et IM_CptImmo comme le compte d'immobilisation de la fiche. Sage précise que les renseignements de famille sont repris par défaut lors de la saisie d'une immobilisation, mais qu'ils peuvent être modifiés au niveau du bien.

Le pré-contrôle applique donc une règle prudente :

- Si IM_CptImmo est renseigné, la valeur d'acquisition est regroupée sous ce compte individuel.
- Si IM_CptImmo est vide et que la famille possède FA_AEImmo, ce dernier est présenté comme compte candidat avec les immobilisations et montants concernés ; il n'est pas utilisé comme compte effectif sans confirmation.
- Si les deux sont absents, la fiche est signalée sans compte candidat.
- Une famille dupliquée est rejetée et ne peut fournir de compte candidat non ambigu.

Le rapport .MAE expose les soldes des comptes candidats dans une rubrique distincte de celle des comptes individuels. Les écarts restent indicatifs et ne déclenchent aucune affectation ni écriture. Cette distinction évite de confondre un défaut de saisie de la fiche, une valeur par défaut de famille et une modification volontaire du compte sur le bien.

## Validation explicite du mapping des comptes avant import

Après les rapports .IMO et .MAE contrôlés, compléter le CSV de mapping produit par la commande de prévisualisation. Chaque compte source doit avoir une cible ERP active, un rôle explicite et la valeur APPROUVE dans la colonne validation.

Commande de contrôle (lecture seule) :

    python manage.py valider_mapping_reprise_sage_immobilisations "D:\Exports\rapport_mae.json" "D:\Exports\mapping_comptes.csv" --rapport "D:\Exports\mapping_controle.json"

Rôles admis et classes attendues :

- IMMOBILISATION : compte source et cible de classe 2, hors comptes 28 et 29.
- AMORTISSEMENT : comptes 28.
- DEPRECIATION : comptes 29.
- DOTATION : comptes 68.
- REPRISE_DEPRECIATION : comptes 79.
- AUTRE : autre rôle explicitement documenté et approuvé.

Les cibles peuvent être regroupées : plusieurs comptes Sage peuvent pointer vers un même compte ERP si cette décision est validée. En revanche, un compte source ne peut apparaître qu'une seule fois. Le contrôle refuse les sources absentes du rapport .IMO, les comptes cibles inexistants ou inactifs, les rôles incompatibles et les lignes non approuvées.

Cette commande valide uniquement le mapping. Elle ne crée aucune immobilisation, ne génère aucune dotation et ne passe aucune écriture. L'import transactionnel idempotent reste une étape distincte, conditionnée au rapprochement réel des soldes 2/28/29 et à l'approbation métier.



## Mise à jour du 2 décembre 2026 — précision des dotations 691/697

Le mapping propose maintenant deux rôles distincts, selon le Guide d'application du SYSCOHADA révisé :

- `DOTATION_PROVISION_EXPLOITATION` pour les comptes 691 (notamment 6911, 6913 et 6914) ;
- `DOTATION_PROVISION_FINANCIERE` pour les comptes 697 (notamment 6971 et 6972).

L'ancien rôle `DOTATION_PROVISION` reste accepté pour les fichiers déjà validés, mais un avertissement invite à le remplacer par le rôle précis. Un compte 69 non classé en 691/697 n'est pas deviné : le rôle source suggéré reste vide et une revue humaine est nécessaire.

Les deux validateurs (.MAE et mapping dédié) appliquent la même compatibilité. Les tests vérifient les deux suggestions, le refus d'intervertir les rôles et la lecture des anciens mappings. Aucun compte cible n'est proposé, aucune écriture n'est créée et l'import reste désactivé.

Référence : Guide d'application du SYSCOHADA révisé, sections sur les dotations aux dépréciations (p. 80) et les provisions pour risques et charges (p. 84–86) : https://www.ohada.com/uploads/actualite/3504/Guide-d-application-du-SYSCOHADA.pdf#page=80.


## Mise à jour du 2 décembre 2026 — alias bornés à la racine source

La compatibilité des anciens mappings est conservée sans autoriser de permutation comptable :

- `DOTATION` reste un alias du rôle 68 uniquement ;
- `DOTATION_PROVISION` reste accepté pour 691 et 697, mais la cible doit garder exactement la même racine (691→691, 697→697) ;
- `REPRISE_DEPRECIATION` et `REPRISE_PROVISION_DEPRECIATION` restent acceptés pour 791/797, mais la cible doit garder exactement la racine source (791→791, 797→797).

Les deux validateurs (.MAE et mapping dédié) appliquent cette contrainte. Les tests couvrent l'acceptation des alias historiques, l'avertissement de modernisation et le refus des cibles croisées. Les imports et écritures restent désactivés.


## Mise à jour du 2 décembre 2026 — cible EC_NoLink sans orientation présumée

Le contrôle ne nomme plus la cible « origine » par défaut. Le manuel officiel Sage 100 V12.25 (actualisation juillet 2026, pages 104–110) décrit un enregistrement qui pointe vers l'écriture d'à-nouveau générée ; une réponse vérifiée de Sage Community décrit le lien depuis le report vers l'écriture d'origine. Le CSV produit par le nouveau script utilise donc `EC_NoLinkCible` et `EC_ANTypeCible`. Le validateur vérifie l'existence de la cible et son identifiant, conserve son type, mais laisse `orientation_lien=non_deduite`.

Les exports historiques avec `EC_NoLinkOrigine` restent acceptés comme alias de compatibilité. Ils ne sont plus interprétés comme une preuve du sens du lien. Les tests couvrent les deux orientations, la cible orpheline, la cible incohérente, un `EC_ANTypeCible` hors domaine et la lecture d'un ancien CSV. Le SQL reste strictement en lecture seule et le nombre de jeux de résultats ne change pas.

Référence officielle : https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=260804122453677#page=107

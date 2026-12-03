# Écarts restants — comptabilité analytique (skill erp-transport-analytique-multiplans)

État au 29/11/2026, branche `ccr-5592a371-fusjt2` (base de départ : CI #1075 verte). « Fait » = codé et testé ; le reste est listé ici, sans prétendre
qu'il existe. Le nouveau test de ventilation multi-véhicules ajouté dans cette reprise attend sa validation CI.

| # | Écart | Pourquoi ce n'est pas fait | Décision ou donnée attendue |
|---|---|---|---|
| 1 | **Ventilation fractionnée** (une ligne 100 000 → 60 000 car A + 40 000 car B dans un même plan ; refus de 100 % + 100 %) | Le moteur attribue une ligne à un seul élément par axe. Une table de ventilations dérivées (proposée par le skill) est un changement de structure : il faut d'abord savoir quelles charges répartir et selon quelles clés. | Liste des charges communes à répartir (assurance flotte, siège, loyers multi-gares…) et clés (km, voyages, places-km). Rien n'est réparti d'office en attendant. |
| 2 | ~~Canaux de vente CAN~~ — **FAIT** (27/11) | CAN est distinct du point de vente : GUICHET, WEB, APP, REVENDEUR. Billets, colis payés, retenues d'annulation et ports dus ; le canal source est conservé pour les pièces reçues d'une autre agence. Tests SQLite et SQL Server. | — |
| 3 | ~~Agence ≠ gare~~ — **FAIT** (26/10) | Gare de type « Agence » (plusieurs par grande ville) ou « Point de vente » rattaché. | — |
| 4 | ~~Droits par gare / par propriétaire~~ — **DÉCIDÉ** | Chaque agence a son propre serveur ; les droits sont réglés localement sur chaque serveur (Fichier › Autorisations d'accès). | — |
| 5 | ~~Fraîcheur des données par agence~~ — **FAIT** (27/11) | Bandeau sur le plan, les balances, les états détaillés, les budgets et les états véhicules/propriétaires au siège. Source : `Agence.derniere_reception` et `sequence_integree`, mises à jour à l'import d'un lot. Les agences sans lot sont visibles sans être déclarées hors ligne ; aucune sonde réseau ni seuil arbitraire n'est utilisé. | — |
| 6 | ~~Export Excel XLSX et PDF natif~~ — **FAIT** (27/11) | Les balances d'axe et états détaillés exportent CSV, XLSX et PDF natif multipage (A4 paysage, A3 pour les journaux larges), avec en-têtes répétés, période et pagination. Les montants et pièces proviennent des mêmes états que l'écran ; l'export ne crée aucune écriture. | Tests : `apps.comptabilite.tests_analytique_exports`. |
| 7 | **Client bureau Windows** | La fenêtre « Comptabilité analytique » ouvre les états dans le navigateur (pas d'écran natif). | — |
| 8 | ~~Services : salaires répartis sur un véhicule comptés « Conduite »~~ — **CORRIGÉ DANS LE CODE** | `PeriodePaie.valider` conserve l'employé et la section `SV-` du service historique sur chaque ligne, même lorsque `Employe.repartition()` ventile le coût sur un ou plusieurs véhicules. Le test existant couvre l'affectation habituelle ; un nouveau test couvre une répartition 50/50 sur deux véhicules. | Validation du nouveau test dans la CI déclenchée par cette reprise. |

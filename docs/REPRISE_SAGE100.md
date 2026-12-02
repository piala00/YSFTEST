# Reprise d'un dossier Sage 100 SQL Server dans l'ERP

Référence : skill `sage100-sql-server-structure-v5-v12` (catalogue documentaire du manuel « Structure des bases
Sage 100 V12.20 »). **Sage n'est jamais modifié** : on lit, on exporte en CSV, l'ERP importe.

## Ce qui est repris (tout le dossier : comptabilité et gestion commerciale)

| Données | Table Sage | Dans l'ERP |
|---|---|---|
| `depots` | F_DEPOT | Dépôts (le dépôt principal Sage devient le dépôt principal) |
| `familles` | F_FAMILLE | Familles d'articles (type 0 uniquement) |
| `comptes` | F_COMPTEG | Plan comptable (comptes de détail ; comptes de total ignorés) |
| `journaux` | F_JOURNAUX | Journaux : achats, ventes, trésorerie (avec compte), général → OD ; situation exclue |
| `sections` | F_COMPTEA | Plans et sections analytiques (même code dans deux plans : préfixé du n° de plan) |
| `taxes` | F_TAXE | Taux de taxes (sens, taux, compte) |
| `tiers` | F_COMPTET | Clients et fournisseurs, compte collectif, payeur, catégorie tarifaire, plafond d'encours |
| `articles` | F_ARTICLE | Articles, famille, suivi de stock, prix |
| `tarifs` | F_ARTCLIENT | Prix par catégorie tarifaire (tarifs propres à un client signalés, non repris) |
| `stocks` | F_ARTSTOCK | Stock d'ouverture par dépôt, valorisé au coût Sage, mini / maxi |
| `ecritures` | F_ECRITUREC | Écritures de l'exercice en cours jusqu'à la bascule, **ligne à ligne** : pièces, libellés, tiers, **lettrage** ; norme nationale, journaux de situation exclus |
| `analytique` | F_ECRITUREA | Ventilations analytiques (premier plan : l'ERP a une section par ligne) |
| `documents`, `lignes` | F_DOCENTETE, F_DOCLIGNE | Pièces en cours (devis, commandes, BL non facturés, retours…), factures non soldées, et historique depuis la date choisie ; **n° Sage conservé**, ni stock ni écriture générés |
| `echeances` | F_DOCREGL | Échéance et reste dû de chaque facture |
| `reglements`, `imputations` | F_CREGLEMENT, F_REGLECH | Règlements non imputés : « en attente de rattachement » ; part déjà réglée des factures |
| `soldes` | F_ECRITUREC | Variante : soldes d'ouverture seuls (si les écritures détaillées ne sont pas reprises) |

Non repris : gammes, lots et séries, tarifs propres à un client, budgets, pièces archivées, fabrication.

## Synchronisation pendant la transition, puis bascule (U7)

Ce n'est pas un import unique : l'ERP devient une **copie synchronisée** du dossier Sage, puis le remplace.

1. **Choix du dossier** (ERP › Fichier › *Reprise d'un dossier existant*) : **serveur** (ordinateur), puis **instance
   SQL** (détectée par le registre Windows sur le poste local et par le service SQL Server Browser, UDP 1434, sur le
   réseau ; vide = instance par défaut ; saisie libre si la détection échoue), puis **base de données** (liste des bases
   de l'instance qui contiennent un dossier, avec la raison sociale lue dans P_DOSSIER). Le dossier synchronisé est
   mémorisé (`ORDINATEUR\INSTANCE/BASE`) et reproposé ; un autre est refusé.
   **Simulation** : rapport complet, rien n'est enregistré.
2. **Première synchronisation** (taper `SYNCHRONISER`) : la société passe en mode *copie synchronisée* (badge orange
   dans la barre du haut, avec l'heure de la dernière synchronisation). La saisie continue dans Sage ; l'ERP refuse
   les validations de pièces, règlements, opérations de caisse, inventaires et écritures, pour éviter les doubles
   saisies. Consultation, états et contrôles sont disponibles.
3. **Synchronisations suivantes** : à la main (même bouton) ou automatiquement toutes les heures
   (`6-SYNCHRONISATION-AUTOMATIQUE.bat`, commande `python manage.py synchroniser_dossier` : même serveur, instance et
   base que la première synchronisation ; compte SQL éventuel : `SYNCHRO_UTILISATEUR`, `SYNCHRO_MOT_DE_PASSE` dans `.env`). Chaque passage
   reporte les **créations, modifications et suppressions** : fiches mises à jour ; écritures et pièces comparées par
   clé d'origine et empreinte (seules celles qui ont changé sont refaites, le n° ERP est conservé) ; stock aligné
   par des ajustements tracés ; une facture qui a disparu de la liste des non soldées est soldée, une pièce en cours
   transformée dans Sage est marquée transformée. Un passage non conforme est annulé en entier.
4. Chaque passage (simulation ou synchronisation, manuel ou automatique) est consigné : date, données jusqu'au,
   conformité, volumes créés · mis à jour · supprimés, rapport complet (tableau *Derniers passages*).
5. **Bascule** : arrêter la saisie dans Sage, synchroniser une dernière fois, vérifier, puis taper `BASCULER`.
   La bascule exige que le dernier passage soit une synchronisation conforme. La synchronisation s'arrête
   définitivement, la saisie s'ouvre dans l'ERP ; l'événement est inscrit au journal d'audit.

Un poste ne synchronise qu'un dossier : un autre dossier est refusé (pas de mélange). Le nom « Sage » n'apparaît
pas dans le logiciel (« ancien logiciel », « dossier d'origine »).

## Deux façons de lire Sage

1. **Lecture directe (recommandée)** : ERP › Fichier › *Reprise d'un dossier existant* (administrateur), ou
   `python manage.py reprise_sage --serveur .\INSTANCE --base DOSSIER --debut-exercice 2026-01-01 --date-bascule 2026-10-31`.
   L'ERP lit d'abord les colonnes présentes (INFORMATION_SCHEMA), n'exécute que des SELECT (toute autre instruction est
   refusée par le code) et se connecte en `ApplicationIntent=ReadOnly`.
2. **CSV** : `python manage.py reprise_sage --sql` donne le script d'export ; un fichier par donnée, puis `--dossier`.

Jeu de test fictif : `apps/core/reprise_sage/exemple_sql/base_sage_fictive.sql` (base Sage fictive à monter sur un
SQL Server de test) et `apps/core/reprise_sage/exemple_complet/` (les mêmes données en CSV, utilisées par les tests).

## Procédure

1. **Sur une copie de test du dossier Sage**, avec un compte SQL en lecture seule : ouvrir
   `apps/core/reprise_sage/export_sage100_lecture_seule.sql` (ou `python manage.py reprise_sage --sql`),
   régler `@DebutExercice` et `@DateBascule`, exécuter, enregistrer chaque grille dans le CSV indiqué.
2. Toutes les colonnes figurent au catalogue V12.20. Sur une version plus ancienne, si une colonne facultative
   n'existe pas, la retirer de la requête (les obligatoires sont listées par `--correspondance`).
3. Dans l'ERP (base neuve, `init_erp` fait, exercice ouvert à la date de bascule) :

       python manage.py reprise_sage --dossier exports --date-bascule 2027-01-01

   C'est une **simulation** : rien n'est enregistré. Lire le rapport.
4. Rapprocher avec Sage à la même date : balance générale (totaux = `soldes.csv`), balance des tiers,
   inventaire valorisé (quantité et valeur = contrôles « stock » du rapport).
5. Quand tout est conforme : relancer avec `--appliquer` (et `--rapport reprise.txt` pour garder la trace).
   Si un contrôle est en écart, l'import est annulé en entier.
6. Recommencer sur la base réelle le jour de la bascule. L'import est rejouable : les fiches sont mises à jour,
   le stock et les soldes d'ouverture ne sont jamais passés deux fois.

Jeu d'exemple fictif : `apps/core/reprise_sage/exemple/`.

## Contrôles du rapport

- Quantité totale et valeur du stock : Sage (F_ARTSTOCK) = ERP après reprise.
- Équilibre des soldes Sage : total débit = total crédit, sinon blocage.
- Soldes repris dans le journal AN = soldes nets de `soldes.csv`.
- Anomalies ligne par ligne : stock négatif, article ou dépôt inconnu, compte hors plan SYSCOHADA (non
  numérique ou classe 0), tiers inconnu dans les soldes, plusieurs dépôts principaux.

## Points de prudence (skill)

- Statut des colonnes : « DOCUMENTÉ V12.20 » = présent dans le manuel V12.20, **pas** observé sur votre
  installation ; « À CONFIRMER » = absent du catalogue. Les versions V5 à V11 ne sont pas attestées.
- `stocks.csv` reprend AS_QteSto seule : ne pas y ajouter quantités réservées, commandées ou préparées (RGX001).
- `soldes.csv` part du **premier jour de l'exercice en cours** (à-nouveaux compris). Partir du début du dossier
  compterait deux fois les exercices clôturés.
- `soldes.csv` prend la **date comptable** (période JM_Date + jour EC_Jour), pas EC_Date qui est la date de
  saisie ; il garde la norme nationale (EC_Norme 0 ou 1, jamais l'IFRS seule) et écarte les journaux de
  situation (JO_Type = 4). Ces filtres sont déduits du manuel V12.20 (skill `sage100-sql-hebergement`) :
  la comparaison avec la balance Sage les valide. Bascule conseillée en début d'exercice.
- CT_Encours est un plafond, pas un solde : le solde de chaque tiers vient des écritures.

## Correspondance des colonnes

```

depots.csv ← F_DEPOT
  DE_No           obligatoire DOCUMENTÉ V12.20  C067         Code du dépôt
  DE_Intitule     obligatoire DOCUMENTÉ V12.20  CX071        Intitulé
  DE_Principal    facultatif  DOCUMENTÉ V12.20  CX077        Dépôt principal (1 = oui)
  DE_Ville        facultatif  DOCUMENTÉ V12.20  CX075        Ville

familles.csv ← F_FAMILLE
  FA_CodeFamille  obligatoire DOCUMENTÉ V12.20  C068         Code famille
  FA_Intitule     obligatoire DOCUMENTÉ V12.20  CX001        Libellé
  FA_Type         facultatif  DOCUMENTÉ V12.20  C069         Seul le type 0 (famille de détail) est repris

comptes.csv ← F_COMPTEG
  CG_Num          obligatoire DOCUMENTÉ V12.20  C085         Numéro de compte
  CG_Intitule     obligatoire DOCUMENTÉ V12.20  M01 V12.20   Intitulé du compte

tiers.csv ← F_COMPTET
  CT_Num          obligatoire DOCUMENTÉ V12.20  C070         Code tiers
  CT_Intitule     obligatoire DOCUMENTÉ V12.20  M01 V12.20   Raison sociale
  CT_Type         obligatoire DOCUMENTÉ V12.20  M01 V12.20   0 = client, 1 = fournisseur ; les autres types sont ignorés
  CG_NumPrinc     facultatif  DOCUMENTÉ V12.20  M01 V12.20   Compte collectif
  CT_Ville        facultatif  DOCUMENTÉ V12.20  M01 V12.20   Ville
  CT_Telephone    facultatif  DOCUMENTÉ V12.20  M01 V12.20   Téléphone
  CT_EMail        facultatif  DOCUMENTÉ V12.20  M01 V12.20   E-mail
  CT_Sommeil      facultatif  DOCUMENTÉ V12.20  M01 V12.20   1 = en sommeil (repris inactif)
  CT_NumPayeur    facultatif  DOCUMENTÉ V12.20  M01 V12.20   Tiers payeur (égal à CT_Num quand le tiers règle lui-même)

articles.csv ← F_ARTICLE
  AR_Ref          obligatoire DOCUMENTÉ V12.20  C058         Référence
  AR_Design       obligatoire DOCUMENTÉ V12.20  C060         Désignation
  FA_CodeFamille  facultatif  DOCUMENTÉ V12.20  C059         Famille
  AR_SuiviStock   facultatif  DOCUMENTÉ V12.20  CX015        0 = sans suivi de stock, autre valeur = suivi
  AR_Sommeil      facultatif  DOCUMENTÉ V12.20  IX006        1 = en sommeil (repris inactif)
  AR_PrixAch      facultatif  DOCUMENTÉ V12.20  M01 V12.20   Prix d'achat HT
  AR_PrixVen      facultatif  DOCUMENTÉ V12.20  M01 V12.20   Prix de vente HT

stocks.csv ← F_ARTSTOCK
  AR_Ref          obligatoire DOCUMENTÉ V12.20  C061         Article
  DE_No           obligatoire DOCUMENTÉ V12.20  C062         Dépôt
  AS_QteSto       obligatoire DOCUMENTÉ V12.20  CX032        Quantité en stock (ni réservée, ni commandée : règle RGX001)
  AS_MontSto      obligatoire DOCUMENTÉ V12.20  CX033        Valeur du stock : coût d'entrée = AS_MontSto / AS_QteSto
  AS_QteMini      facultatif  DOCUMENTÉ V12.20  CX030        Stock minimum du dépôt
  AS_QteMaxi      facultatif  DOCUMENTÉ V12.20  CX031        Stock maximum du dépôt

soldes.csv ← F_ECRITUREC
  CG_Num          obligatoire DOCUMENTÉ V12.20  C080         Compte général
  CT_Num          obligatoire DOCUMENTÉ V12.20  C081         Compte tiers (vide si aucun)
  Debit           obligatoire DOCUMENTÉ V12.20  C077 + C078  Somme EC_Montant où EC_Sens = 0
  Credit          obligatoire DOCUMENTÉ V12.20  C077 + C078  Somme EC_Montant où EC_Sens = 1
```


## Immobilisations historiques — rapprochement .IMO / .MAE

Le champ `EC_NoLink` relie une écriture à une autre écriture de `F_ECRITUREC`, mais le rapport ne doit pas présumer le sens de ce lien. Le manuel officiel Sage 100 V12.25 (actualisation juillet 2026, pages 104–110) décrit, pour une écriture donnée, le lien vers l'écriture d'à-nouveau générée. Une réponse vérifiée de Sage Community décrit le lien depuis l'écriture de report vers l'écriture d'origine. Pour ne pas transformer cette différence de contexte en hypothèse métier, l'export `.MAE` expose désormais `EC_NoLinkCible` et `EC_ANTypeCible` après auto-jointure en lecture seule (`lien.EC_No = e.EC_NoLink`). Le pré-contrôle vérifie que la cible existe, que son identifiant correspond à `EC_NoLink` et que son `EC_ANType` est dans le domaine 0 à 4 lorsqu'il est fourni. Il conserve la direction comme « non déduite » ; il n'affirme pas que la cible est nécessairement l'origine. Les anciens CSV contenant `EC_NoLinkOrigine` restent acceptés comme alias historique de la cible, sans interprétation sémantique.

`EC_NoLink` n'est pas unique ; aucune unicité n'est imposée. Références : [manuel officiel Sage 100 V12.25, actualisation juillet 2026, champ EC_NoLink et EC_ANType, pages 104–110](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=260804122453677#page=107) ; [réponse vérifiée Sage Community sur le report à nouveau et l'écriture d'origine](https://communityhub.sage.com/fr/sage-100/f/discussion-generale/246340/lien-entre-les-ecritures-de-report-a-nouveau-et-son-ecriture-d-origine).

Le pré-contrôle en lecture seule du parc immobilisé et du grand livre comptable est décrit dans [le guide de reprise des immobilisations Sage 100](retour/GPT_REPRISE_SAGE_MAE_2026-12-01.md). Le guide précise le script SQL, les huit exports, les commandes de contrôle, les limites de version et les conditions préalables à l'import transactionnel.

## Rattachements hiérarchiques des immobilisations Sage

Dans Sage 100 Immobilisations, `IM_CodeRattache` identifie l'immobilisation principale à laquelle une fiche secondaire est rattachée. Les biens restent gérés individuellement ; ce lien ne doit donc ni fusionner leurs valeurs ni créer une écriture comptable commune. Sage documente également une profondeur maximale de dix niveaux.

La migration 0019 reconstitue d'abord les liens déjà présents dans les instantanés des reprises antérieures, uniquement si la chaîne est complète, acyclique et limitée à dix niveaux. L'import ERP matérialise ensuite les nouveaux liens par `Immobilisation.immobilisation_principale`. Il résout les relations après la création de toutes les fiches du lot : l'ordre des lignes CSV n'a pas d'incidence. Un lot incrémental peut réutiliser un principal déjà importé dans le même dossier source. Les références absentes, les cycles et les chaînes de plus de dix niveaux sont refusés avant toute écriture ERP. Le code source reste conservé dans l'instantané `RepriseSageImmobilisation`.

Ce rattachement hiérarchique est distinct de la nomenclature « composé/composant » de Sage (option « Considérer l'immobilisation comme un composé »). L'import ne déclenche pas de cession groupée et ne fusionne pas les fiches.

Référence Sage : [Gérer les immobilisations composées et de type composé/composant — solution 211010150070348](https://fr-kb.sage.com/portal/app/portlets/results/viewsolution.jsp?solutionid=211010150070348).


## Rôles du mapping comptable des immobilisations

Le mapping distingue les comptes de bilan des comptes de dotation et de reprise. Le rôle est choisi et approuvé par
l'expert-comptable ; le validateur vérifie ensuite que le compte source Sage et le compte cible ERP appartiennent
aux classes attendues. Il ne déduit jamais un compte cible.

| Rôle du mapping | Préfixe SYSCOHADA admis | Portée |
|---|---|---|
| `IMMOBILISATION` | classe 2 hors 28/29 | Valeur brute des biens |
| `AMORTISSEMENT` | 28 | Amortissements cumulés |
| `DEPRECIATION` | 29 | Dépréciations cumulées |
| `DOTATION_AMORTISSEMENT` (alias historique `DOTATION`) | 68 | Dotations aux amortissements |
| `DOTATION_PROVISION_EXPLOITATION` | 691 | Dotations aux provisions et dépréciations d’exploitation |
| `DOTATION_PROVISION_FINANCIERE` | 697 | Dotations aux provisions et dépréciations financières |
| `DOTATION_PROVISION` (alias historique) | 691 ou 697 | Compatibilité des anciens mappings uniquement |
| `REPRISE_PROVISION_DEPRECIATION_EXPLOITATION` | 791 | Reprises de provisions et dépréciations d'exploitation |
| `REPRISE_PROVISION_DEPRECIATION_FINANCIERE` | 797 | Reprises de provisions et dépréciations financières |
| `REPRISE_PROVISION_DEPRECIATION` (alias historiques `REPRISE_DEPRECIATION`) | 791 ou 797 | Compatibilité des anciens mappings uniquement |
| `REPRISE_AMORTISSEMENT` | 798 | Reprises d'amortissements |
| `REPRISE_SUBVENTION` | 799 | Reprises de subventions d'investissement |
| `AUTRE` | sans préfixe imposé | Exception explicitement approuvée et justifiée |

Les comptes 68, 69 et 79 ne sont pas interchangeables : le compte 68 concerne les dotations aux amortissements ;
le 69 les dotations aux provisions et dépréciations ; au sein du compte 79, le 791 concerne les reprises
d'exploitation et le 797 les reprises financières. Les comptes 798 et 799 restent distincts pour les reprises
d'amortissements et de subventions d'investissement. Le validateur refuse notamment qu'un compte 798 ou 799 soit présenté comme une reprise 791/797.

Les alias `DOTATION`, `DOTATION_PROVISION`, `REPRISE_DEPRECIATION` et `REPRISE_PROVISION_DEPRECIATION` restent acceptés pour les modèles existants, avec un avertissement. Leur cible reste liée à la racine précise du compte source : `DOTATION` est limité à 68 ; `DOTATION_PROVISION` conserve 691→691 ou 697→697 ; les alias de reprise conservent 791→791 ou 797→797. Un alias ne peut donc jamais faire passer une dotation d’exploitation en dotation financière, ni une reprise 791 en reprise 797. Les nouveaux modèles utilisent les rôles distincts 691/697 et 791/797. Un compte 69 qui ne commence ni par 691 ni par 697 ne reçoit pas de suggestion automatique : il exige une revue manuelle. La validation du mapping ne déclenche toujours aucune écriture :
la date d'ouverture, les soldes complets, les contreparties et l'équilibre global doivent être rapprochés séparément.

Référence de contrôle : Guide d'application du SYSCOHADA révisé, notamment les reprises 7913/7914 (exploitation),
7972 (financières), 798 (amortissements) et 799 (subventions), p. 82 :
https://www.ohada.com/uploads/actualite/3504/Guide-d-application-du-SYSCOHADA.pdf#page=82.


Référence de la distinction 691/697 : Guide d'application du SYSCOHADA révisé, application sur les dépréciations (comptes 691 et 697, p. 80) et provisions pour risques et charges (comptes 6911 et 6971, p. 84–86) :
https://www.ohada.com/uploads/actualite/3504/Guide-d-application-du-SYSCOHADA.pdf#page=80.


## Lecture du type d'à-nouveau Sage (EC_ANType)

Le rapport .MAE conserve les codes numériques et ajoute `types_a_nouveau` avec le libellé documenté pour chaque valeur observée :

| EC_ANType | Signification Sage 100 |
|---:|---|
| 0 | Non (écriture hors à-nouveau) |
| 1 | Écriture reprise détail |
| 2 | Écriture reprise solde |
| 3 | Écriture d'à-nouveau manuel |
| 4 | Écriture d'à-nouveau résultat |

Les comptes, montants, `EC_CType` et liens `EC_NoLink` restent contrôlés séparément. Le libellé ne déclenche aucune conversion ni aucune écriture. Une valeur hors domaine reste une erreur de contrôle, et n'est jamais reclassée automatiquement.

Référence : [Sage 100 V12.25 — Structure des bases, champ EC_ANType, pages 104–108 (actualisation juillet 2026)](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=260804122453677#page=105).


## Cessions Sage — montants, natures et statut comptable

Le fichier `27_cessions.csv` conserve les champs documentés de la table Sage `F_CESSION` :
`CE_Quantite` (quantité cédée), `CE_NatCess`, `CE_ValCess`, `CE_Regle` (règle de TVA),
`CE_Taux`, `CE_TVA`, `CE_Commentaire`, `CE_No`, `CE_ValueCT`, `CE_ValueLT`,
`CE_TVAReversee`, `CE_Vnc`, `CE_AmoEco`, `CE_AmoResidu`, `CE_Regime`,
`CE_Reprise`, `CE_AmoEcolFRS`, `CE_Cloture` et `CE_MajCpta`.
Le rapport détaille chaque cession par immobilisation et produit une synthèse par nature et par état
de mise en comptabilité, sans fusionner les valeurs des plans d'amortissement. `CE_Quantite` reste
visible par événement et est cumulée uniquement à l'intérieur d'une même immobilisation. Elle n'est
pas additionnée entre biens dans les synthèses par nature ou statut : la structure Sage fournit une
quantité numérique, mais aucune unité commune entre immobilisations. Les valeurs de TVA,
amortissements résiduels et IFRS restent séparées des montants du grand livre. Les cinq champs
ajoutés à la prévisualisation restent facultatifs à la lecture des anciens CSV, mais le script SQL actuel
les sélectionne et les contrôle dans le schéma Sage avant export.

Le contrôle de la règle de TVA applique le domaine Sage documenté : 0 = aucune règle, 1 = immeuble.
Le taux reste une valeur numérique source (il n'est pas recalculé à partir du montant de TVA).
Le commentaire est conservé tel quel. Les amortissements résiduels et économiques IFRS sont
totalisés séparément, sans les additionner à la VNC ni les substituer aux montants du grand livre.
Le manuel de structure Sage documente le domaine numérique 0 à 9 de `CE_NatCess`, mais pas le libellé de chaque code ; le rapport conserve donc le code brut sans lui attribuer une signification non vérifiée.

**Limite volontaire :** `CE_No` est le compteur de la table `F_CESSION`, pas `EC_No` de
`F_ECRITUREC`. `CE_MajCpta` indique l'état de mise à jour comptable mais ne fournit pas la clé
de l'écriture générée. Le rapport ne prétend donc pas rapprocher une cession individuellement avec
une écriture du grand livre et ne compare pas le total historique des cessions à un solde GL.

Pour le SYSCOHADA révisé, les cessions non courantes relèvent des comptes 81/82 ; les cessions
courantes, fréquentes et récurrentes — notamment chez les transporteurs — relèvent des comptes
654/754. Le code conserve la nature Sage et les montants sans choisir automatiquement entre ces
comptes : la qualification dépend de la réalité de l'activité et doit être approuvée par le responsable
comptable. Les comptes 81/82 et 654/754 ne sont pas interchangeables.

Références :
- [Sage 100 — Structure de F_CESSION, champ CE_Quantite (quantité cédée, réel double) et champs de cession (V12.10, actualisation 2026, pages 349–351)](https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937#page=349).
- [Guide d'application SYSCOHADA révisé — cessions non courantes 81/82 et cessions courantes 654/754, page 70](https://axexpertise.com/wp-content/uploads/2020/02/Guide-d-application-du-SYSCOHADA-1.pdf#page=70).

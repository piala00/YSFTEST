# Inventaire physique des immobilisations — 1er décembre 2026

Branche de travail : \`gpt/inventaire-physique-immobilisations-20261201\`  
Cible : \`ccr-5592a371-fusjt2\`  
Base : \`f9899dbf34939cafeb200de08295c3ea15daf6d7\`

## Périmètre livré dans ce lot

- Ouverture d'une campagne à une date passée ou courante.
- Instantané des fiches acquises à cette date et non sorties comptablement avant cette date.
- Conservation du numéro, de la désignation, de la série, de l'emplacement, du véhicule et des valeurs brutes, amortissements, dépréciations et VNC du snapshot.
- Saisie de la présence, de l'état physique, de la série, de l'emplacement et du véhicule constatés.
- Détection des biens absents, des écarts d'identification/localisation et des états non conformes.
- Clôture bloquée tant que chaque ligne n'a pas été comptée ou justifiée.
- Observations immuables après clôture.

## Séparation comptable

L'inventaire est un constat extra-comptable. Il ne modifie ni les fiches d'immobilisations, ni les amortissements, ni les dépréciations, ni les comptes généraux. Aucune écriture n'est générée automatiquement. Les écarts sont transmis à une procédure de correction distincte, après validation comptable.

## Références consultées

- AUDCIF/SYSCOHADA révisé : articles 16 et 17 relatifs au relevé physique et au contrôle par inventaire.
- Guide d'application du SYSCOHADA révisé, note 3A « Immobilisation brute » : tableau d'ouverture, acquisitions, diminutions et clôture du montant brut.  
  https://www.ohada.com/uploads/actualite/3504/Guide-d-application-du-SYSCOHADA.pdf

La règle d'évaluation et les écritures d'ajustement restent du ressort de la comptabilité. Aucun taux fiscal ni compte de régularisation n'est présumé.

## Limites non couvertes

- Saisie des biens trouvés sans fiche d'immobilisation.
- Étiquettes QR/barcode et application mobile hors ligne.
- Import contrôlé du parc historique antérieur à la migration.
- Génération automatique d'écritures de régularisation : volontairement exclue.

## Tests ciblés ajoutés

- Snapshot daté : exclusion des acquisitions futures, des biens déjà sortis et des dotations/dépréciations postérieures.
- Refus de clôture si une ligne reste sans observation.
- Bien absent avec justification.
- Écarts série/emplacement/état sans altération de la fiche.
- Parcours écran complet.
- Vérification qu'aucune écriture comptable n'est créée.


## Export de terrain (XLSX)

Le détail d'une campagne propose un export Excel en lecture seule avec deux feuilles :

- **Données** : UID et numéro du bien, désignation, références attendues/constatées, véhicule, valeurs du snapshot, présence, état, écarts, commentaire et traçabilité de l'observation.
- **Critères** : référence et UID de la campagne, date, intitulé, statut, auteur et horodatages.

Le classeur reprend les valeurs du snapshot ; il ne crée aucune écriture et n'importe pas automatiquement des corrections. Les champs texte sont écrits comme texte Excel afin qu'une désignation commençant par le signe égal ne devienne pas une formule.

Le test vérifie le contenu, les types numériques, la protection contre les formules, l'accès authentifié et l'absence de mouvement comptable.

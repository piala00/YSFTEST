# Biens trouvés sans fiche — inventaire physique P0.4

Date : 1er décembre 2026  
Branche de travail : `gpt/biens-trouves-sans-fiche-20261201`  
Cible : `ccr-5592a371-fusjt2`

## Règle métier

Un bien découvert physiquement mais absent du registre des immobilisations est enregistré comme **constat non référencé**. Il n'est pas transformé automatiquement en immobilisation et ne génère aucune écriture. La désignation, la référence observée, le numéro de série, l'emplacement, l'immatriculation éventuelle, l'état et un montant estimatif facultatif sont conservés pour rapprochement et décision comptable ultérieurs.

L'estimation est explicitement marquée « non comptabilisée ». Aucun compte, taux fiscal, amortissement ou valeur d'entrée n'est présumé.

## Comportement

- Une campagne peut être ouverte même si aucun actif inscrit n'est attendu à la date choisie.
- Le constat non référencé possède un UID UUID stable.
- La répétition du même POST avec le même UID et le même contenu est idempotente ; la réutilisation de cet UID avec un contenu différent est refusée.
- Les ajouts verrouillent la campagne et sont refusés après clôture.
- La clôture accepte une campagne contenant uniquement des biens trouvés sans fiche, mais refuse une campagne entièrement vide.
- Les lignes d'actifs inscrits restent soumises à l'observation obligatoire ou à une justification d'absence.
- L'export XLSX distingue les immobilisations des constats non référencés et protège les textes contre l'interprétation en formules.

## Séparation comptable et limites

Aucun actif n'est créé, aucune fiche existante n'est modifiée, aucune écriture n'est générée. La reconnaissance comptable éventuelle doit passer par une procédure séparée, avec pièces justificatives et validation de la comptabilité. Le QR/barcode et l'application mobile hors ligne restent des lots distincts.

## Concurrence et performances

- L'ajout et la clôture prennent le verrou de la campagne dans le même ordre ; le test concurrent SQL Server vérifie qu'un bien ne peut pas être ajouté après une clôture réussie et qu'une campagne vide ne peut pas être clôturée.
- Le listing précharge les lignes d'actifs et les constats non référencés ; les compteurs parcourent les objets préchargés pour éviter une requête par campagne.
- Les estimations non finies et négatives sont refusées côté service et modèle.

## Tests ajoutés

- Campagne sans actif inscrit, ajout d'un bien non référencé, clôture et refus d'ajout après clôture.
- Idempotence d'un UID et refus de son réemploi avec un contenu différent.
- Parcours écran de création et clôture.
- Export XLSX avec distinction des types de constat, estimation non comptabilisée et protection anti-formule.

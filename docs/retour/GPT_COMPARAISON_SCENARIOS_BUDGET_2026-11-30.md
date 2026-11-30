# Comparaison des scénarios budgétaires — 30/11/2026

## Périmètre livré dans cette révision

- Comparaison de deux budgets ou plus, à exercice et axe analytique identiques.
- Séries mensuelles et cumuls progressifs, sans nouveau modèle ni migration.
- Réel lu par le service budget/réel existant ; les montants hors budget restent inclus dans le résultat réel.
- Sensibilité non persistée : variation indépendante des produits et des charges, de -100 % à +100 %.
- Export CSV de la même sélection et des mêmes dates, avec une ligne mensuelle et un cumul progressif après chaque mois.
- Aucun enregistrement de simulation et aucune écriture comptable créés.

## Convention de période

Le budget mensuel suit la convention existante : un mois sélectionné apporte son montant budgété complet. Le réel suit les dates exactes choisies à l'intérieur de ce mois. La page affiche explicitement cette différence pour les périodes partielles.

## Tests ajoutés

- Valeurs mensuelles, cumuls et sensibilité produits/charges.
- Réutilisation du réel commun entre scénarios et absence de création d'écriture.
- Refus de mélanger exercices ou axes.
- Écran de comparaison et export CSV.

Les résultats d'exécution seront ajoutés après la CI du commit qui contient cette fonctionnalité.

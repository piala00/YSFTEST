# Immobilisations — premier lot de développement (28/11/2026)

Branche : `ccr-5592a371-fusjt2`.

## Périmètre

- Fichier des immobilisations : numéro interne, désignation, référence/série, emplacement, dates, valeur d'origine, valeur résiduelle, compte d'actif et rattachement facultatif à un véhicule.
- Une ligne d'achat du magasin avec destination « IMMOBILISATION » crée automatiquement une fiche liée à la ligne et à l'écriture d'acquisition, dans la même transaction.
- Paramétrage par bien : mise en service, durée en mois, compte 28, compte 68 et journal OD.
- Calcul linéaire au prorata des jours calendaires. Les cumuls arrondis aux bornes garantissent que des périodes contiguës rejoignent exactement la base amortissable.
- Comptabilisation atomique, consécutive et sans chevauchement ; la charge conserve l'axe véhicule si le bien y est affecté.
- Écrans de registre, détail, paramétrage et historique des dotations.

## Règles et limites

- Aucun compte 28/68, durée, taux fiscal ou valeur résiduelle n'est imposé. Les paramètres sont à valider par l'expert-comptable.
- Seule la méthode linéaire au prorata des jours calendaires est livrée. Dégressif, unités d'œuvre, cessions, mises au rebut, réévaluations, composants et inventaires physiques restent à développer.
- Les acquisitions historiques antérieures à la migration ne sont pas importées automatiquement ; le registre permet une saisie manuelle. La reprise contrôlée du parc existant fera l'objet d'un lot distinct.
- Les paramètres d'amortissement et l'affectation véhicule sont figés après la première dotation ; une correction doit passer par une procédure dédiée.
- La convention de prorata calendaire doit être confirmée par l'expert-comptable avant usage sur des comptes réels.

## Tests ajoutés

- Douze périodes contiguës, égalité exacte à la base amortissable.
- Écritures équilibrées, comptes 68/28, chronologie et absence de doublon.
- Refus des périodes hors durée et des comptes incompatibles.
- Création de fiche depuis un achat immobilisé.
- Rollback si le journal est clôturé.
- Accès aux écrans du registre et du détail.

La validation des tests ciblés, de SQL Server et de la CI complète reste à obtenir sur le commit publié.

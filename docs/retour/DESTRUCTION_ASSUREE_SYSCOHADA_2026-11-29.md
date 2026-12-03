# Destruction assurée d'une immobilisation — 29 novembre 2026

## Périmètre fonctionnel

Le parcours `REBUT_ASSURE` est réservé à la destruction totale d'un actif qui sort définitivement du patrimoine. La sortie du bien (81/28/2 ou 654/28/2) est comptabilisée à la date du sinistre. L'indemnité est reconnue séparément, à la date de l'accord ou de la créance certaine sur l'assureur.

- HAO : débit 485 (ou trésorerie classe 5), crédit 82.
- Cession courante : débit 414 (ou trésorerie classe 5), crédit 754.
- L'assureur est un tiers fournisseur actif lorsque la contrepartie est une créance.
- Aucun taux de TVA n'est appliqué à l'indemnité dans ce parcours.
- Un sinistre partiel réparé avec maintien de l'actif en service n'est pas une destruction : le compte 7582 relève d'un traitement distinct.

## Contrôles automatisés ajoutés

- Date d'indemnisation non antérieure à la destruction.
- Compte produit 82/754 conforme au régime HAO/courant.
- Compte de créance 485/414 conforme au régime, ou trésorerie classe 5.
- Assureur obligatoire et actif sur une créance.
- Journal OD et écriture équilibrée.
- Unicité de l'indemnité par sortie et transaction atomique.
- Parcours écran et migration Django.

## Références

- Guide d'application du SYSCOHADA révisé, OHADA, §4.3 « Destruction » et §4.4 « Vente », pages 70–71 : https://www.ohada.com/uploads/actualite/3504/Guide-d-application-du-SYSCOHADA.pdf
- Plan comptable SYSCOHADA, fonctionnement du compte 82 : https://www.ohada.com/uploads/actualite/6692/SYSCEBNL.pdf
- Date de consultation : 29 novembre 2026.

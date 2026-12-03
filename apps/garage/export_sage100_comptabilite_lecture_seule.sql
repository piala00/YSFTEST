/*
ERP Transport Afrique Centrale — pré-contrôle du grand livre Sage 100 (.MAE)
Références de structure : Sage 100 V8.00 (manuel 2021) et V12.10 (manuel 2026).

LECTURE SEULE. Le script ne crée, ne modifie ni ne supprime aucune donnée.
Exécuter dans la base comptable .MAE, après vérification du nom de base.

EXPORTER CHAQUE GRILLE DE RÉSULTATS DANS UN CSV DISTINCT :
01_colonnes_mae.csv
02_comptes_generaux.csv
03_journaux.csv
04_sections_analytiques.csv
05_repartitions_analytiques.csv
06_mouvements_comptes_2_28.csv
07_soldes_comptes_2_28.csv
08_mouvements_journaux.csv
09_mouvements_analytiques.csv
10_mouvements_comptes_68_69_79.csv
11_soldes_comptes_68_69_79.csv
12_mouvements_analytiques_68_69_79.csv

Avant les exports, contrôler le premier résultat (INFORMATION_SCHEMA.COLUMNS).
Ce script utilise les champs présents dans la documentation Sage 100 V8.00 (2021)
et V12.10 (2026). Le contrôle COL_LENGTH ci-dessous arrête le script avant les
exports si une colonne requise manque dans l'installation V9/V11/V12 réelle.

La date d'arrêt est facultative : NULL = toutes les écritures disponibles ;
remplacer NULL par une date ISO, par exemple '2026-12-31', pour borner les exports.
Les comptes et mouvements de classe 2 restent détaillés. Les classes 68/69/79
sont exportées séparément pour rapprocher dotations et reprises. EC_CType
(normal/central) n'est jamais fusionné. EC_NoLink et EC_ANType sont conservés ; la cible est exportée
sous EC_NoLinkCible/EC_ANTypeCible, sans supposer qu'elle est toujours l'origine ou toujours l'à-nouveau.

Les soldes 2/28/29 et 68/69/79 sont des soldes de grand livre, pas une valeur brute
d'immobilisation. Le seul périmètre 68/69/79 ne permet pas de vérifier l'équilibre
complet des écritures, car les contreparties ne sont pas exportées ici.
Les écarts .IMO/.MAE sont à expliquer avec acquisitions, sorties, amortissements,
dépréciations, virements de poste et écritures de régularisation. Aucune écriture
de reprise n'est générée par ce script.
*/

SET NOCOUNT ON;
DECLARE @DateArret date = NULL;

-- 01. Schéma réellement installé : contrôler avant les autres requêtes.
SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, ORDINAL_POSITION,
       CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = 'dbo'
  AND TABLE_NAME IN (
      'F_COMPTEG', 'F_JOURNAUX', 'F_COMPTEA',
      'F_COMPTEGA', 'F_ECRITUREC', 'F_JMOUV', 'F_ECRITUREA'
  )
ORDER BY TABLE_NAME, ORDINAL_POSITION;

-- Arrêt explicite si le schéma local ne possède pas tous les champs utilisés.
IF COL_LENGTH('dbo.F_COMPTEG', 'CG_Num') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEG', 'CG_Type') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEG', 'CG_Intitule') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEG', 'N_Nature') IS NULL
   OR COL_LENGTH('dbo.F_JOURNAUX', 'JO_Num') IS NULL
   OR COL_LENGTH('dbo.F_JOURNAUX', 'JO_Intitule') IS NULL
   OR COL_LENGTH('dbo.F_JOURNAUX', 'CG_Num') IS NULL
   OR COL_LENGTH('dbo.F_JOURNAUX', 'JO_Type') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEA', 'N_Analytique') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEA', 'CA_Num') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEA', 'CA_Intitule') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEA', 'CA_Type') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEGA', 'CG_Num') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEGA', 'N_Analytique') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEGA', 'CA_Num') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEGA', 'CG_ATRepart') IS NULL
   OR COL_LENGTH('dbo.F_COMPTEGA', 'CG_AVRepart') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'JO_Num') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_No') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_NoLink') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'JM_Date') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_Jour') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_Date') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_Piece') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_RefPiece') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'CG_Num') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'CT_Num') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_Intitule') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_Sens') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_Montant') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_CType') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_ANType') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREC', 'EC_Cloture') IS NULL
   OR COL_LENGTH('dbo.F_JMOUV', 'JO_Num') IS NULL
   OR COL_LENGTH('dbo.F_JMOUV', 'JM_Date') IS NULL
   OR COL_LENGTH('dbo.F_JMOUV', 'JM_Cloture') IS NULL
   OR COL_LENGTH('dbo.F_JMOUV', 'JM_Impression') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREA', 'EC_No') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREA', 'N_Analytique') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREA', 'EA_Ligne') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREA', 'CA_Num') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREA', 'EA_Montant') IS NULL
   OR COL_LENGTH('dbo.F_ECRITUREA', 'EA_Quantite') IS NULL
BEGIN
    THROW 51000, 'Schéma Sage .MAE incompatible : consulter le premier résultat INFORMATION_SCHEMA.COLUMNS avant tout export.', 1;
END;

-- 02. Plan comptable : comptes généraux, nature et type (détail/total).
SELECT CG_Num, CG_Type, CG_Intitule, N_Nature
FROM dbo.F_COMPTEG
ORDER BY CG_Num, CG_Type;

-- 03. Journaux : code, libellé, type et compte de trésorerie éventuel.
SELECT JO_Num, JO_Intitule, CG_Num, JO_Type
FROM dbo.F_JOURNAUX
ORDER BY JO_Num;

-- 04. Sections analytiques : le numéro de plan fait partie de l'identité.
SELECT N_Analytique, CA_Num, CA_Intitule, CA_Type
FROM dbo.F_COMPTEA
ORDER BY N_Analytique, CA_Num, CA_Type;

-- 05. Répartitions par compte et plan analytique.
SELECT CG_Num, N_Analytique, CA_Num, CG_ATRepart, CG_AVRepart
FROM dbo.F_COMPTEGA
ORDER BY CG_Num, N_Analytique, CA_Num;

-- 06. Mouvements des comptes de classe 2, sans perdre les liens historiques.
SELECT
    e.JO_Num,
    e.EC_No,
    ISNULL(e.EC_NoLink, 0) AS EC_NoLink,
    lien.EC_No AS EC_NoLinkCible,
    lien.EC_ANType AS EC_ANTypeCible,
    e.JM_Date,
    e.EC_Jour,
    DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) AS date_comptable,
    e.EC_Date,
    e.EC_Piece,
    e.EC_RefPiece,
    e.CG_Num,
    e.CT_Num,
    e.EC_Intitule,
    e.EC_Sens,
    e.EC_Montant,
    ISNULL(e.EC_CType, 0) AS EC_CType,
    ISNULL(e.EC_ANType, 0) AS EC_ANType,
    e.EC_Cloture
FROM dbo.F_ECRITUREC AS e
LEFT JOIN dbo.F_ECRITUREC AS lien
    ON lien.EC_No = e.EC_NoLink
   AND ISNULL(e.EC_NoLink, 0) <> 0
WHERE e.CG_Num LIKE '2%'
  AND (
      @DateArret IS NULL
      OR DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) <= @DateArret
  )
ORDER BY e.CG_Num, e.JM_Date, e.EC_Jour, e.JO_Num, e.EC_No;

-- 07. Totaux par compte et type de centralisation, calculés à la même date.
SELECT
    e.CG_Num,
    ISNULL(e.EC_CType, 0) AS EC_CType,
    COUNT_BIG(*) AS nombre_lignes,
    SUM(CASE WHEN e.EC_Sens = 0 THEN e.EC_Montant ELSE 0 END) AS total_debit,
    SUM(CASE WHEN e.EC_Sens = 1 THEN e.EC_Montant ELSE 0 END) AS total_credit,
    SUM(CASE
        WHEN e.EC_Sens = 0 THEN e.EC_Montant
        WHEN e.EC_Sens = 1 THEN -e.EC_Montant
        ELSE 0
    END) AS solde_debit_moins_credit,
    @DateArret AS date_arret
FROM dbo.F_ECRITUREC AS e
WHERE e.CG_Num LIKE '2%'
  AND (
      @DateArret IS NULL
      OR DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) <= @DateArret
  )
GROUP BY e.CG_Num, ISNULL(e.EC_CType, 0)
ORDER BY e.CG_Num, ISNULL(e.EC_CType, 0);

-- 08. État de clôture des périodes par journal (information de contrôle).
SELECT JO_Num, JM_Date, JM_Cloture, JM_Impression
FROM dbo.F_JMOUV
ORDER BY JO_Num, JM_Date;

-- 09. Imputations analytiques des écritures de classe 2.
-- Les champs comptables répétés permettent de vérifier le rattachement EC_No.
SELECT
    e.EC_No,
    e.CG_Num,
    e.JO_Num,
    e.JM_Date,
    e.EC_Sens,
    e.EC_Montant,
    ISNULL(e.EC_CType, 0) AS EC_CType,
    ISNULL(e.EC_ANType, 0) AS EC_ANType,
    a.N_Analytique,
    a.EA_Ligne,
    a.CA_Num,
    a.EA_Montant,
    a.EA_Quantite
FROM dbo.F_ECRITUREA AS a
INNER JOIN dbo.F_ECRITUREC AS e ON e.EC_No = a.EC_No
WHERE e.CG_Num LIKE '2%'
  AND (
      @DateArret IS NULL
      OR DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) <= @DateArret
  )
ORDER BY e.CG_Num, e.JM_Date, e.EC_No, a.N_Analytique, a.EA_Ligne;

-- 10. Mouvements des comptes de dotations et reprises (classes 68, 69 et 79).
-- Le périmètre est distinct des comptes patrimoniaux ; EC_No reste globalement unique.
SELECT
    e.JO_Num, e.EC_No, ISNULL(e.EC_NoLink, 0) AS EC_NoLink,
    lien.EC_No AS EC_NoLinkCible,
    lien.EC_ANType AS EC_ANTypeCible, e.JM_Date, e.EC_Jour,
    DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) AS date_comptable,
    e.EC_Date, e.EC_Piece, e.EC_RefPiece, e.CG_Num, e.CT_Num, e.EC_Intitule,
    e.EC_Sens, e.EC_Montant, ISNULL(e.EC_CType, 0) AS EC_CType,
    ISNULL(e.EC_ANType, 0) AS EC_ANType, e.EC_Cloture
FROM dbo.F_ECRITUREC AS e
LEFT JOIN dbo.F_ECRITUREC AS lien
    ON lien.EC_No = e.EC_NoLink
   AND ISNULL(e.EC_NoLink, 0) <> 0
WHERE (e.CG_Num LIKE '68%' OR e.CG_Num LIKE '69%' OR e.CG_Num LIKE '79%')
  AND (@DateArret IS NULL OR DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) <= @DateArret)
ORDER BY e.CG_Num, e.JM_Date, e.EC_Jour, e.JO_Num, e.EC_No;

-- 11. Totaux par compte et type de centralisation pour les classes 68/69/79.
SELECT
    e.CG_Num, ISNULL(e.EC_CType, 0) AS EC_CType, COUNT_BIG(*) AS nombre_lignes,
    SUM(CASE WHEN e.EC_Sens = 0 THEN e.EC_Montant ELSE 0 END) AS total_debit,
    SUM(CASE WHEN e.EC_Sens = 1 THEN e.EC_Montant ELSE 0 END) AS total_credit,
    SUM(CASE WHEN e.EC_Sens = 0 THEN e.EC_Montant WHEN e.EC_Sens = 1 THEN -e.EC_Montant ELSE 0 END) AS solde_debit_moins_credit,
    @DateArret AS date_arret
FROM dbo.F_ECRITUREC AS e
WHERE (e.CG_Num LIKE '68%' OR e.CG_Num LIKE '69%' OR e.CG_Num LIKE '79%')
  AND (@DateArret IS NULL OR DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) <= @DateArret)
GROUP BY e.CG_Num, ISNULL(e.EC_CType, 0)
ORDER BY e.CG_Num, ISNULL(e.EC_CType, 0);

-- 12. Imputations analytiques des mouvements de dotations et reprises.
SELECT
    e.EC_No, e.CG_Num, e.JO_Num, e.JM_Date, e.EC_Sens, e.EC_Montant,
    ISNULL(e.EC_CType, 0) AS EC_CType, ISNULL(e.EC_ANType, 0) AS EC_ANType,
    a.N_Analytique, a.EA_Ligne, a.CA_Num, a.EA_Montant, a.EA_Quantite
FROM dbo.F_ECRITUREA AS a
INNER JOIN dbo.F_ECRITUREC AS e ON e.EC_No = a.EC_No
WHERE (e.CG_Num LIKE '68%' OR e.CG_Num LIKE '69%' OR e.CG_Num LIKE '79%')
  AND (@DateArret IS NULL OR DATEADD(DAY, e.EC_Jour - 1, CONVERT(date, e.JM_Date)) <= @DateArret)
ORDER BY e.CG_Num, e.JM_Date, e.EC_No, a.N_Analytique, a.EA_Ligne;

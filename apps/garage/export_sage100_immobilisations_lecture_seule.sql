/*
ERP OHADA — EXPORT DE REPRISE DU PARC IMMOBILISÉ SAGE 100
Cible : base SQL Server de Sage 100 Immobilisations (.IMO), et non la base
Comptabilité (.MAE) ni la base Gestion commerciale (.GCM).

VERSION DE RÉFÉRENCE : Sage 100 V12.10 — manuel officiel « Structure des bases
Sage 100 », dernière actualisation indiquée : janvier 2026.
Source : https://fr-kb.sage.com/portal/app/portlets/results/viewdocument.jsp?solutionid=230113095648937

SÉCURITÉ :
- Ce fichier ne contient que des SELECT.
- Il ne crée, ne modifie et ne supprime aucune donnée Sage.
- Exécuter les requêtes séparément dans SSMS, sur une copie de sauvegarde
  d'abord, puis exporter chaque grille en CSV UTF-8 avec les en-têtes.
- Ne pas lancer sur une base .MAE ou .GCM.
- Les champs peuvent varier selon la version et les correctifs installés.
  Exécuter d'abord le contrôle INFORMATION_SCHEMA ci-dessous. Si un champ
  manque, ne pas le remplacer par un champ supposé : vérifier le manuel de la
  version installée et adapter la liste avant l'export.
- Les données exportées servent à une reprise contrôlée et à un rapprochement.
  Ce script ne comptabilise aucune écriture et ne constitue pas une validation
  SYSCOHADA des soldes d'ouverture.

FICHIERS CSV À PRODUIRE :
01_colonnes.csv, 02_lieux.csv, 03_immobilisations.csv,
04_plans_amortissement.csv, 05_ventilations_analytiques.csv,
06_dotations.csv, 07_cessions.csv, 08_historiques.csv.
*/

-- 01 — Contrôle des tables et colonnes disponibles dans le dossier .IMO.
SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, ORDINAL_POSITION
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_NAME IN (
    'F_LIEU',
    'F_IMMOBILISATION',
    'F_IMMOAMORT',
    'F_IMMOANAL',
    'F_DOTATION',
    'F_CESSION',
    'F_IMMOHISTO'
)
ORDER BY TABLE_NAME, ORDINAL_POSITION;

-- 02 — Lieux des biens : permet de conserver l'affectation physique d'origine.
SELECT
    LI_No, LI_Intitule, LI_Adresse, LI_Complement, LI_CodePostal,
    LI_Ville, LI_Respons, LI_Principal, LI_Region, LI_Pays,
    LI_EMail, LI_Telephone, LI_Telecopie
FROM dbo.F_LIEU
ORDER BY LI_No;

-- 03 — Fichier maître des immobilisations.
-- Les cinq plans Sage sont exportés séparément dans F_IMMOAMORT et les
-- dotations dans F_DOTATION ; IM_DotEco/IM_DotFiscal restent des totaux de
-- contrôle, pas des écritures à réimporter tels quels.
SELECT
    IM_Code, IM_CodeRattache, IM_Intitule, IM_Complement, FA_CodeFamille,
    LI_No, CG_Num, IM_Piece, IM_ValAcq, IM_DateAcq, IM_DateServ,
    IM_Quantite, IM_Type, IM_NatFisc, IM_NatAcq,
    IM_BaseAmort01, IM_BaseAmort02, IM_BaseAmort03, IM_BaseAmort04, IM_BaseAmort05,
    IM_ModeAmort01, IM_NbAnnee01, IM_NbMois01, IM_Depart01, IM_Coef01, IM_Prorata01,
    IM_CptImmo, IM_QteRestante, IM_TypeCession, IM_DotEco, IM_DotFiscal,
    IM_TotCession, IM_MajCpta, IM_Etat, CT_Num,
    IM_Compte01, IM_Compte02, IM_Compte03, IM_Compte04, IM_Compte05,
    IM_Compte06, IM_Compte07, IM_Compte08, IM_Compte09, IM_Compte10,
    IM_Compte11, IM_Compte12, IM_Compte13, IM_Compte14,
    IM_TypeImmo, IM_TypeOrigine, IM_DateRachat, IM_Debut, IM_Fin,
    IM_Loyer, IM_Residu, IM_Cout, IM_Locative, IM_Reintegre, IM_TypePeriod
FROM dbo.F_IMMOBILISATION
ORDER BY IM_Code;

-- 04 — Taux annuels par plan (économique, fiscal, natif, IFRS).
SELECT IM_Code, IA_TypeAmo, IA_Annee, IA_Taux
FROM dbo.F_IMMOAMORT
ORDER BY IM_Code, IA_TypeAmo, IA_Annee;

-- 05 — Ventilations analytiques attachées aux immobilisations.
SELECT IM_Code, IL_indice, N_Analytique, CA_Num, IL_TRepart, IL_VRepart
FROM dbo.F_IMMOANAL
ORDER BY IM_Code, IL_indice, N_Analytique, CA_Num;

-- 06 — Dotations historiques.
-- DO_Etat = 20 correspond aux simulations : elles sont exclues de la reprise.
-- Les autres états sont conservés avec leur statut d'origine pour permettre
-- un rapprochement ; ne pas sommer plusieurs plans (DO_TypeAmo) ensemble.
SELECT
    IM_Code, DO_TypeAmo, DO_DebutExo, DO_FinExo, DO_Etat, DO_MajCpta,
    DO_ValDeb, DO_Dotation, CE_No, DO_DateDeb, DO_DateFin, DO_EtatOrig
FROM dbo.F_DOTATION
WHERE DO_Etat <> 20
ORDER BY IM_Code, DO_TypeAmo, DO_DebutExo, DO_DateDeb, DO_DateFin, DO_Etat;

-- 07 — Cessions et mises au rebut historiques.
SELECT
    IM_Code, CE_Date, CE_Quantite, CE_NatCess, CE_ValCess, CE_Regle,
    CE_Taux, CE_TVA, CE_Commentaire, CE_No, CE_ValueCT, CE_ValueLT,
    CE_TVAReversee, CE_Vnc, CE_AmoEco, CE_AmoResidu, CE_Regime,
    CE_Reprise, CE_AmoEcolFRS, CE_Cloture, CE_MajCpta
FROM dbo.F_CESSION
ORDER BY IM_Code, CE_Date, CE_No;

-- 08 — Historique des changements de paramètres et de valeurs.
SELECT
    IM_Code, IH_Date, IH_Type, IH_ValPrec, IH_NbAnnee01, IH_NbAnnee02,
    IH_NbMois01, IH_NbMois02, IH_ImmoAnc, IH_AmoAnc, IH_VNC01, IH_VNC02,
    IH_TypeAnnexe, IH_BaseAmort01, IH_BaseAmort02, IH_Quantite, IH_No,
    IH_DateDeb, IH_ValNouv, IH_MajCpta, IH_QuantitePrec, IH_IFRS
FROM dbo.F_IMMOHISTO
ORDER BY IM_Code, IH_DateDeb, IH_No;

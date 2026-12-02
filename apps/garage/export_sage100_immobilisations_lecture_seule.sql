/*
ERP Transport Afrique Centrale — reprise contrôlée du parc Sage 100 Immobilisations
Référence documentaire : Sage 100 V12.10, structure des fichiers, édition 2026.

LECTURE SEULE : aucune écriture, aucun calcul, aucune clôture, aucune mise à jour comptable.
Exécuter dans la base .IMO, après vérification du nom de base et du schéma.

EXPORTER LES 32 JEUX DE RÉSULTATS DANS DES FICHIERS CSV DISTINCTS :
01_colonnes.csv
02_dossier.csv
03_nature_biens.csv
04_natures_fiscales.csv
05_natures_acquisition.csv
06_natures_sortie.csv
07_reglages_comptables.csv
08_statistiques.csv
09_categories_tp.csv
10_conversion_euro.csv
11_preferences.csv
12_parametres.csv
13_familles.csv
14_familles_amortissement.csv
15_familles_analytique.csv
16_lieux.csv
17_contacts_lieux.csv
18_immobilisations.csv
19_bloc_notes.csv
20_documents.csv
21_numeros_serie.csv
22_plans_amortissement.csv
23_ventilations_analytiques.csv
24_coefficients_degressifs.csv
25_exercices.csv
26_dotations.csv
27_cessions.csv
28_historiques.csv
29_virements_poste.csv
30_loyers.csv
31_enumeres_statistiques.csv
32_enumeres_taxes.csv

Dans SSMS, enregistrer chaque grille de résultats séparément. Ne pas fusionner les fichiers.
La première requête donne le schéma réel. Pour Sage V9/V11, comparer les colonnes
avant d'exécuter les autres requêtes : ne pas supposer que le schéma V12.10 est identique.

Les chemins de F_IMMOBILISATIONMEDIA sont des références, pas les fichiers eux-mêmes.
Copier les pièces jointes depuis leur stockage d'origine et contrôler chaque chemin séparément.
La table F_IMMONOTE est exportée séparément pour conserver les blocs-notes.

Les simulations de dotation sont exclues : DO_Etat=20 ou DO_EtatOrig=20.
Les plans économique, fiscal, natif et IFRS restent distincts.
Aucune écriture de reprise n'est créée : les soldes des comptes 2/28 et les journaux
doivent être rapprochés séparément avec la base comptable .MAE avant toute importation.
*/

SET NOCOUNT ON;

-- 01. Inventaire réel des colonnes : contrôler le schéma avant les exports.
SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, ORDINAL_POSITION,
       CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = 'dbo'
  AND TABLE_NAME IN (
    'P_DOSSIERIMMO','P_NATUREBIEN','P_NATUREFISC','P_NATUREACQ',
    'P_NATURESORTIE','P_REGLAGES','P_STATIMMO','P_CATEGORIETP',
    'P_CONVEUROIMMO','P_PREFERENCESIMMO','P_PARAMETREIMMO',
    'F_FAMILLEIMMO','F_FAMAMORT','F_FAMANAL','F_LIEU','F_LIEUCONTACT',
    'F_IMMOBILISATION','F_IMMONOTE','F_IMMOBILISATIONMEDIA','F_IMMOSERIE',
    'F_IMMOAMORT','F_IMMOANAL','F_COEFFICIENT','F_REGLAGE','F_DOTATION',
    'F_CESSION','F_IMMOHISTO','F_VIREMENTPOSTE','F_LOYER',
    'F_ENUMSTATIMMO','F_ENUMSTATTP'
  )
ORDER BY TABLE_NAME, ORDINAL_POSITION;


-- Les colonnes de dotation et d'historique sont contrôlées avant leur lecture.
-- DO_MajCpta et IH_MajCpta sont des états de comptabilisation, pas des clés EC_No.
IF COL_LENGTH('dbo.F_IMMOBILISATION', 'IM_Compte01') IS NULL
   OR COL_LENGTH('dbo.F_IMMOBILISATION', 'IM_Compte03') IS NULL
   OR COL_LENGTH('dbo.F_IMMOBILISATION', 'IM_CumulMajCptaEco') IS NULL
   OR COL_LENGTH('dbo.F_IMMOBILISATION', 'IM_CumulMajCptaDerog') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'IM_Code') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_TypeAmo') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_DebutExo') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_FinExo') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_Etat') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_EtatOrig') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_MajCpta') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_ValDeb') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_Dotation') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'CE_No') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_DateDeb') IS NULL
   OR COL_LENGTH('dbo.F_DOTATION', 'DO_DateFin') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IM_Code') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_Date') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_DateDeb') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_No') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_Type') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_ValPrec') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_ValNouv') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_VNC01') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_VNC02') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_ImmoAnc') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_AmoAnc') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_MajCpta') IS NULL
   OR COL_LENGTH('dbo.F_IMMOHISTO', 'IH_IFRS') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_No') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Date') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Quantite') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_NatCess') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_ValCess') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Regle') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Taux') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_TVA') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Commentaire') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_ValueCT') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_ValueLT') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_TVAReversee') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Vnc') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_AmoEco') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_AmoResidu') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Regime') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Reprise') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_AmoEcolFRS') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_Cloture') IS NULL
   OR COL_LENGTH('dbo.F_CESSION', 'CE_MajCpta') IS NULL
BEGIN
    THROW 51001, 'Schéma Sage Immobilisations incompatible avec le contrat dotations/historiques/cessions ; consulter le premier résultat INFORMATION_SCHEMA.COLUMNS.', 1;
END;

-- 02. Dossier, devise de tenue de compte et dernière période archivée.
SELECT N_DeviseCompte, D_ArchivePeriode
FROM dbo.P_DOSSIERIMMO;

-- 03. Référentiel des natures de biens.
SELECT B_Intitule, B_Suivi, B_Type, B_Immeuble, cbIndice
FROM dbo.P_NATUREBIEN
ORDER BY cbIndice;

-- 04. Référentiel des natures fiscales.
SELECT NF_Intitule, NF_TauxTP, NF_TauxTF, NF_TauxTV, cbIndice
FROM dbo.P_NATUREFISC
ORDER BY cbIndice;

-- 05. Référentiel des natures d'acquisition.
SELECT P_NatureAcqu, cbIndice
FROM dbo.P_NATUREACQ
ORDER BY cbIndice;

-- 06. Référentiel des natures de sortie et règles de reprise.
SELECT NS_Intitule, NS_Reprise, NS_Renouvellement, cbIndice
FROM dbo.P_NATURESORTIE
ORDER BY cbIndice;

-- 07. Comptes de dotation, amortissement, cession, provisions et journaux.
SELECT R_PremExo, R_BaseProrata,
       R_Reglage01, R_Reglage02, R_Reglage03, R_Reglage04, R_Reglage05,
       R_Reglage06, R_Reglage07, R_Reglage08, R_Reglage09, R_Reglage10,
       R_Reglage11, R_Reglage12, R_Reglage13, R_Reglage14, R_Reglage15,
       R_DebutExo, R_FinExo, R_Confirmation, R_FormatQte,
       JO_NumExercice, JO_NumSituation, JO_NumExerciceIFRS, JO_NumSituationIFRS,
       cbMarq
FROM dbo.P_REGLAGES;

-- 08. Libellés des champs statistiques des immobilisations.
SELECT P_StatImmo, cbIndice
FROM dbo.P_STATIMMO
ORDER BY cbIndice;

-- 09. Référentiel des catégories de taxe professionnelle.
SELECT TP_Intitule, TP_Taux, TP_Plancher, TP_Plafond, cbIndice
FROM dbo.P_CATEGORIETP
ORDER BY cbIndice;

-- 10. État de la bascule euro de la base immobilisations.
SELECT C_BasculeCompte
FROM dbo.P_CONVEUROIMMO;

-- 11. Préférences de calcul et de comptabilisation Sage.
SELECT PR_Virement, PR_Degressif, PR_DotAnter, PR_CalculCession,
       PR_ReportArrondi, PR_RecalculValCess, PR_ClotureExercice,
       PR_DateDot, PR_ComptaDotMens, PR_ECRegroupe, cbMarq
FROM dbo.P_PREFERENCESIMMO;

-- 12. Paramètres analytiques, dates de reprise et normes IFRS.
SELECT P_ChpAnalImmo, P_TypeImposition, P_DateDerReprise,
       P_IntegreLin, P_IntegreDegr, P_IntegreExcept, P_IntegreManu,
       P_ComptaIFRS
FROM dbo.P_PARAMETREIMMO;

-- 13. Familles : comptes 14 rubriques, cinq plans, statistiques et valeurs par défaut.
SELECT FA_CodeFamille, FA_Type, FA_Intitule, FA_NatBiens, FA_NatFisc, FA_AEImmo,
       FA_Compte01, FA_Compte02, FA_Compte03, FA_Compte04, FA_Compte05,
       FA_Compte06, FA_Compte07, FA_Compte08, FA_Compte09, FA_Compte10,
       FA_Compte11, FA_Compte12, FA_Compte13, FA_Compte14,
       FA_ModeAmort01, FA_ModeAmort02, FA_ModeAmort03, FA_ModeAmort04, FA_ModeAmort05,
       FA_NbAnnee01, FA_NbAnnee02, FA_NbAnnee03, FA_NbAnnee04, FA_NbAnnee05,
       FA_NbMois01, FA_NbMois02, FA_NbMois03, FA_NbMois04, FA_NbMois05,
       FA_Depart01, FA_Depart02, FA_Depart03, FA_Depart04, FA_Depart05,
       FA_Prorata01, FA_Prorata02, FA_Prorata03, FA_Prorata04, FA_Prorata05,
       FA_BaseAmort, FA_Plancher,
       FA_Stat01, FA_Stat02, FA_Stat03, FA_Stat04, FA_Stat05,
       FA_Stat06, FA_Stat07, FA_Stat08, FA_Stat09, FA_Stat10,
       N_CategorieTP, FA_EnumPro, CA_Num
FROM dbo.F_FAMILLEIMMO
ORDER BY FA_CodeFamille;

-- 14. Taux annuels des cinq plans d'amortissement par famille.
SELECT FA_CodeFamille, FM_TypeAmo, FM_Annee, FM_Taux
FROM dbo.F_FAMAMORT
ORDER BY FA_CodeFamille, FM_TypeAmo, FM_Annee;

-- 15. Ventilations analytiques par compte de famille.
SELECT FA_CodeFamille, FN_Indice, N_Analytique, CA_Num, FN_TRepart, FN_VRepart
FROM dbo.F_FAMANAL
ORDER BY FA_CodeFamille, FN_Indice, N_Analytique, CA_Num;

-- 16. Lieux physiques des biens.
SELECT LI_No, LI_Intitule, LI_Adresse, LI_Complement, LI_CodePostal, LI_Ville,
       LI_Respons, LI_Principal, LI_Region, LI_Pays, LI_EMail, LI_Telephone, LI_Telecopie
FROM dbo.F_LIEU
ORDER BY LI_No;

-- 17. Contacts rattachés aux lieux.
SELECT LI_No, LC_Nom, LC_Prenom, N_Service, LC_Fonction, LC_Telephone,
       LC_TelPortable, LC_Telecopie, LC_Email, LC_Civilite, N_Contact
FROM dbo.F_LIEUCONTACT
ORDER BY LI_No, N_Contact;

-- 18. Fiches immobilisations : identification, acquisition, cinq plans,
-- comptes, statistiques, fiscalité, contrats et caractéristiques véhicules.
SELECT IM_Code, IM_CodeRattache, IM_Intitule, IM_Complement, FA_CodeFamille, LI_No,
       CG_Num, IM_Piece, IM_ValAcq, IM_DateAcq, IM_DateServ, IM_Quantite,
       IM_Taux, IM_TVADed, IM_Type, IM_NatFisc, IM_NatAcq,
       IM_BaseAmort01, IM_BaseAmort02, IM_BaseAmort03, IM_BaseAmort04, IM_BaseAmort05,
       IM_ModeAmort01, IM_ModeAmort02, IM_ModeAmort03, IM_ModeAmort04, IM_ModeAmort05,
       IM_NbAnnee01, IM_NbAnnee02, IM_NbAnnee03, IM_NbAnnee04, IM_NbAnnee05,
       IM_NbMois01, IM_NbMois02, IM_NbMois03, IM_NbMois04, IM_NbMois05,
       IM_Depart01, IM_Depart02, IM_Depart03, IM_Depart04, IM_Depart05,
       IM_Coef01, IM_Coef02, IM_Coef03, IM_Coef04, IM_Coef05,
       IM_Prorata01, IM_Prorata02, IM_Prorata03, IM_Prorata04, IM_Prorata05,
       IM_CptImmo, IM_QteRestante, IM_TypeCession, IM_DotEco, IM_DotFiscal,
       IM_TotCession, IM_MajCpta, IM_Etat, EC_No, CT_Num,
       IM_Stat01, IM_Stat02, IM_Stat03, IM_Stat04, IM_Stat05,
       IM_Stat06, IM_Stat07, IM_Stat08, IM_Stat09, IM_Stat10,
       IM_Compte01, IM_Compte02, IM_Compte03, IM_Compte04, IM_Compte05,
       IM_Compte06, IM_Compte07, IM_Compte08, IM_Compte09, IM_Compte10,
       IM_Compte11, IM_Compte12, IM_Compte13, IM_Compte14,
       IM_TypeImmo, IM_TypeOrigine, IM_DateRachat, IM_Debut, IM_Fin,
       IM_Loyer, IM_Residu, IM_Cout, IM_Locative, IM_Reintegre, IM_TypePeriod, IM_NbPeriod,
       IM_Immatriculation, IM_DateImm, IM_DatePremCircul, IM_Genre, IM_Marque,
       IM_Carrosserie, IM_Puissance, IM_CodeBarre, IM_GestSerie, IM_CodeCarte,
       IM_CO2, IM_Observation, IM_TauxTV, IM_TauxTP, IM_TauxTF,
       N_CategorieTP, IM_EnumPro, IM_LocativeBiens, IM_Residuel, IM_NonIFRS,
       IM_ContratLocation, IM_Reception, IM_Compose,
       IM_CumulMajCptaEco, IM_CumulMajCptaDerog, IM_CumulMajCptaEcolFRS, IM_DateCreat
FROM dbo.F_IMMOBILISATION
ORDER BY IM_Code;

-- 19. Bloc-notes attachés aux immobilisations.
SELECT IM_Code, IN_Note
FROM dbo.F_IMMONOTE
ORDER BY IM_Code;

-- 20. Métadonnées des documents attachés (les fichiers doivent être copiés séparément).
SELECT IM_Code, ME_Commentaire, ME_Fichier, ME_TypeMIME, ME_Origine
FROM dbo.F_IMMOBILISATIONMEDIA
ORDER BY IM_Code, ME_Fichier;

-- 21. Numéros de série associés aux biens et aux sessions.
SELECT IM_Code, IM_NoSerie, CE_No
FROM dbo.F_IMMOSERIE
ORDER BY IM_Code, IM_NoSerie, CE_No;

-- 22. Taux annuels des cinq plans par immobilisation.
SELECT IM_Code, IA_TypeAmo, IA_Annee, IA_Taux
FROM dbo.F_IMMOAMORT
ORDER BY IM_Code, IA_TypeAmo, IA_Annee;

-- 23. Ventilations analytiques par compte d'immobilisation.
SELECT IM_Code, IL_indice, N_Analytique, CA_Num, IL_TRepart, IL_VRepart
FROM dbo.F_IMMOANAL
ORDER BY IM_Code, IL_indice, N_Analytique, CA_Num;

-- 24. Coefficients dégressifs historiques.
SELECT CO_Type, CO_Date, CO_TroisQuatre, CO_CinqSix, CO_SupSix
FROM dbo.F_COEFFICIENT
ORDER BY CO_Type, CO_Date;

-- 25. Exercices ouverts et clôturés : indispensable pour les soldes d'ouverture.
SELECT RE_DebutExo, RE_FinExo, RE_Cloture
FROM dbo.F_REGLAGE
ORDER BY RE_DebutExo;

-- 26. Dotations par plan, exercice et état ; les simulations sont exclues.
SELECT IM_Code, DO_TypeAmo, DO_DebutExo, DO_FinExo, DO_Etat, DO_MajCpta,
       DO_ValDeb, DO_Dotation, CE_No, DO_DateDeb, DO_DateFin, DO_EtatOrig
FROM dbo.F_DOTATION
WHERE DO_Etat <> 20
  AND (DO_EtatOrig IS NULL OR DO_EtatOrig <> 20)
ORDER BY IM_Code, DO_TypeAmo, DO_DebutExo, DO_Etat;

-- 27. Cessions, VNC, amortissements, plus-values et état de comptabilisation.
SELECT IM_Code, CE_Date, CE_Quantite, CE_NatCess, CE_ValCess, CE_Regle,
       CE_Taux, CE_TVA, CE_Commentaire, CE_No, CE_ValueCT, CE_ValueLT,
       CE_TVAReversee, CE_Vnc, CE_AmoEco, CE_AmoResidu, CE_Regime,
       CE_Reprise, CE_AmoEcolFRS, CE_Cloture, CE_MajCpta
FROM dbo.F_CESSION
ORDER BY IM_Code, CE_Date, CE_No;

-- 28. Historique complet des changements de plans, valeurs, comptes et VNC.
SELECT IM_Code, IH_Date, IH_Type, IH_ValPrec, IH_NbAnnee01, IH_NbAnnee02,
       IH_NbMois01, IH_NbMois02, IH_ImmoAnc, IH_AmoAnc, IH_VNC01, IH_VNC02,
       IH_TypeAnnexe, IH_BaseAmort01, IH_BaseAmort02, IH_Quantite, IH_No,
       IH_DateDeb, IH_ValNouv, IH_MajCpta, IH_QuantitePrec, IH_IFRS
FROM dbo.F_IMMOHISTO
ORDER BY IM_Code, IH_DateDeb, IH_No;

-- 29. Virements poste à poste : anciens et nouveaux comptes immobilisation/amortissement.
SELECT IM_Code, VP_Date, VP_ImmoAnc, VP_ImmoNouv, VP_AmoAnc, VP_AmoNouv
FROM dbo.F_VIREMENTPOSTE
ORDER BY IM_Code, VP_Date;

-- 30. Échéanciers des biens en crédit-bail ou location.
SELECT IM_Code, LO_Date, LO_Etat, LO_Montant
FROM dbo.F_LOYER
ORDER BY IM_Code, LO_Date;

-- 31. Valeurs des champs statistiques.
SELECT SI_Champ, SI_Enumere
FROM dbo.F_ENUMSTATIMMO
ORDER BY SI_Champ, SI_Enumere;

-- 32. Valeurs des catégories de taxe professionnelle.
SELECT ST_Champ, ST_Enumere
FROM dbo.F_ENUMSTATTP
ORDER BY ST_Champ, ST_Enumere;

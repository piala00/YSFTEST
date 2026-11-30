# Correctif désinstallation du service Windows — 29 novembre 2026

## Échec réel observé

CI #1143, job Windows Transport `141463120934`, commit
`fa63ebd713c75305dab45619809cb1d5327c6f49` :

- l'installation, la mise à jour et les deux premières désinstallations ont abouti ;
- la dernière désinstallation, après une installation d'essai, a retourné `Removed all? No` ;
- Inno Setup a laissé trois modules natifs ouverts dans
  `_internal/erp/settings.cp312-win_amd64.pyd`,
  `urls.cp312-win_amd64.pyd` et `wsgi.cp312-win_amd64.pyd` ;
- le nettoyage de recette a échoué à la ligne 164 de
  `tests_navigateur/installateur_p0.py`, qui vérifie réellement l'absence du dossier programme.

Le journal Inno signale `Failed to delete directory (145)` avant de terminer avec
`Removed all? No`. Ce n'est pas un échec de compilation ni un échec de migration N→N+1.

## Cause identifiée

Le script Inno Setup lançait WinSW v2.12.0 avec la commande `stop`, puis
`uninstall`. La documentation WinSW v2 distingue explicitement :

- `stop` : demande l'arrêt du service ;
- `stopwait` : demande l'arrêt et attend que le service soit effectivement arrêté.

Le désenregistrement du service avant la fin réelle de l'arrêt laisse une fenêtre
de course avec le processus serveur qui charge les modules Python compilés.
Le journal de #1143 est cohérent avec ce scénario ; le prochain run doit confirmer
la disparition des processus avant la suppression des fichiers.

Référence officielle WinSW v2 (commande `stopwait`) :
https://winsw.github.io/v2/

La section Inno Setup `[UninstallRun]` exécute les commandes dans l'ordre
déclaré et attend normalement leur fin :
https://jrsoftware.org/inno-setup/documentation/topic_runsection.htm

## Correctif

1. Remplacer `stop` par `stopwait` dans `[UninstallRun]`, avant `uninstall`
   et avant le nettoyage du processus.
2. Ajouter un test unitaire qui verrouille cet ordre et interdit le retour à
   `stop` simple.
3. Après la désinstallation, le workflow Windows vérifie via
   `Win32_Process.ExecutablePath` qu'aucun processus de l'EXE de cette édition
   n'est encore actif. Le contrôle ne tue pas un processus et ne masque donc pas
   un défaut de l'installateur.

## Périmètre

Aucune modification de la comptabilité, des données, des migrations ou du moteur
de simulation. Aucun timeout augmenté, aucun test supprimé, aucune fusion et
aucun déploiement.

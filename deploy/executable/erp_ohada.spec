# Spécification PyInstaller : tout l'ERP dans un programme (dossier ERP-OHADA-<Édition> avec son .exe).
#   ERP_EDITION=transport pyinstaller deploy/executable/erp_ohada.spec      (depuis la racine du dépôt)
# Avant : python manage.py collectstatic --noinput (les fichiers statiques sont inclus tels quels).
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

RACINE = Path(SPECPATH).resolve().parents[1]
sys.path.insert(0, str(RACINE))                        # pour inventorier apps et erp (sous-processus compris)
from apps.licences.cle_editeur import CLES
from apps.licences.identite import verifier_distribution
IDENTITE = verifier_distribution(CLES, version_essai=os.environ.get("ERP_VERSION_ESSAI") == "1")
os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [str(RACINE), os.environ.get("PYTHONPATH", "")]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp.settings")
EDITION = os.environ.get("ERP_EDITION", "transport").lower()
NOM = f"ERP-OHADA-{EDITION.capitalize()}"
TRAVAIL = Path(os.environ.get("ERP_TRAVAIL", RACINE / "build")) / EDITION
TRAVAIL.mkdir(parents=True, exist_ok=True)
(TRAVAIL / "edition.txt").write_text(EDITION, encoding="utf-8")

try:                                                   # pilote SQL Server : inclus s'il est installé
    import mssql  # noqa: F401
    pilote_sql = collect_submodules("mssql")
except ImportError:
    pilote_sql = []
# ReportLab importe PIL dynamiquement dans reportlab.lib.utils. Le paquet client doit donc embarquer
# Pillow et ses extensions natives, même si l’analyse statique ne voit pas cet import optionnel.
pil_donnees, pil_binaires, pil_modules = collect_all("PIL", include_py_files=False)
modules = pilote_sql + pil_modules + (collect_submodules("apps") + collect_submodules("erp") + collect_submodules("django")
           + collect_submodules("rest_framework") + collect_submodules("whitenoise") + collect_submodules("waitress")
           + collect_submodules("cryptography") + collect_submodules("openpyxl")
           + collect_submodules("et_xmlfile") + collect_submodules("reportlab"))  # imports différés invisibles après compilation native
donnees = (pil_donnees + collect_data_files("apps", include_py_files=False) + collect_data_files("django")
           + collect_data_files("rest_framework") + collect_data_files("tzdata") + collect_data_files("reportlab")
           + [(str(RACINE / "templates"), "templates"), (str(RACINE / "staticfiles"), "staticfiles"),
              (str(RACINE / "static"), "static"), (str(TRAVAIL / "edition.txt"), ".")])

# Traductions de Django : français et anglais seulement
donnees = [(src, dst) for src, dst in donnees
           if ("locale" not in Path(dst).parts or {"fr", "en"} & set(Path(dst).parts))
           and not Path(src).name.lower().endswith((".pem", ".key", ".dat", ".erpinst", ".erplic", ".erpdem", ".sqlite3", ".env"))
           and Path(src).name.lower() not in ("cle_publique.txt", "cle-publique.txt")]

a = Analysis([str(RACINE / "deploy" / "executable" / "erp_ohada.py")], pathex=[str(RACINE)], hiddenimports=modules,
             binaries=pil_binaires, datas=donnees, excludes=["tkinter", "django.contrib.gis", "numpy", "yaml", "pandas", "matplotlib",
                       "IPython", "pytest", "playwright"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NOM, console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name=NOM)

# Documentation cliente explicitement autorisée, sans dossiers techniques d'émission.
import shutil  # noqa: E402

DOSSIER = Path(DISTPATH) / NOM
shutil.copy2(RACINE / "deploy" / "executable" / "LISEZ-MOI.txt", DOSSIER / "LISEZ-MOI.txt")
documentation = DOSSIER / "documentation"
if documentation.exists():
    shutil.rmtree(documentation)
documentation.mkdir()
shutil.copy2(RACINE / "deploy" / "executable" / "GUIDE-CLIENT.txt", documentation / "GUIDE-CLIENT.txt")
import json
(documentation / "IDENTITE-DISTRIBUTION.json").write_text(json.dumps(IDENTITE, ensure_ascii=False, indent=2), encoding="utf-8")

"""QNAP-Toolbox — application de bureau pour administrer un NAS QNAP via SSH."""

import sys
from pathlib import Path

__version__ = "5.2.0"
APP_NAME = "QNAP-Toolbox"
APP_AUTHOR = "dotmehdi"                  # éditeur affiché (À propos, installateur)
APP_COPYRIGHT = f"© 2026 {APP_AUTHOR}"
# Dépôt GitHub « propriétaire/projet » dont les Releases annoncent les nouvelles
# versions. Vide = vérification désactivée. Renseigné depuis la publication (audit REL-34).
UPDATE_REPO = "dotmehdi/QNAP-Toolbox"
TRADEMARK_NOTICE = ("QNAP, QTS et QuTS hero sont des marques de QNAP Systems, Inc. "
                    "QNAP-Toolbox est un projet indépendant, ni affilié à QNAP ni "
                    "approuvé par QNAP.")


def resource_path(name: str) -> Path:
    """Fichier livré avec l'application (licence, notices), en développement comme
    dans la version installée (PyInstaller)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / name

"""Captures d'écran de la documentation (données de démonstration, aucun NAS réel).
Usage : python scripts/screenshots.py  → docs/images/*.png"""

import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ["QNAP_TOOLBOX_CONFIG_DIR"] = tempfile.mkdtemp()
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "images"

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from qnap_toolbox.config import Config  # noqa: E402
from qnap_toolbox.ui import style  # noqa: E402
from qnap_toolbox.ui.main_window import MainWindow  # noqa: E402
from qnap_toolbox.ui.pages.containers import ContainersPage  # noqa: E402

DEMO = [
    {"id": "a1", "name": "jellyfin", "image": "jellyfin/jellyfin:latest", "state": "running",
     "health": "healthy", "status": "Up 3 days (healthy)", "ports": "0.0.0.0:8096->8096/tcp"},
    {"id": "b2", "name": "uptime-kuma", "image": "louislam/uptime-kuma:1", "state": "running",
     "health": "healthy", "status": "Up 3 days (healthy)", "ports": "0.0.0.0:3001->3001/tcp"},
    {"id": "c3", "name": "vaultwarden", "image": "vaultwarden/server:latest", "state": "running",
     "health": "unhealthy", "status": "Up 2 hours (unhealthy)", "ports": "0.0.0.0:8081->80/tcp"},
    {"id": "d4", "name": "nginx-proxy", "image": "nginx:stable", "state": "exited", "health": "",
     "status": "Exited (0) 5 days ago", "ports": ""},
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    style.apply_theme(app, "light")
    w = MainWindow(Config())
    w.resize(1280, 780)
    w.show()
    containers = next(p for p in w.pages if isinstance(p, ContainersPage))
    shots = [("light", 0, "accueil"), ("dark", w.pages.index(containers), "conteneurs")]

    def take():
        if not shots:
            app.exit(0)
            return
        theme, page, name = shots.pop(0)
        w._apply_theme_everywhere(theme)
        w._select_page(page)
        if name == "conteneurs":
            containers.set_connected_view(True)
            containers.updates = {"jellyfin": "update", "uptime-kuma": "up_to_date"}
            containers._fill(DEMO)
            containers.table.selectRow(0)
        QTimer.singleShot(300, lambda: (w.grab().save(str(OUT / f"{name}.png")), take()))

    QTimer.singleShot(400, take)
    app.exec()


if __name__ == "__main__":
    main()

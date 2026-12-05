"""Déploiement : coller un docker run / compose, ou partir d'un modèle du catalogue."""

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit

from ...qnap import docker
from ...workers import run_async
from .. import style
from ..widgets import confirm, dim_label, run_operation, show_error
from . import BasePage

# Modèles d'applications self-hosted populaires (chemins sous le partage Container).
CATALOG: dict[str, str] = {
    "Uptime-Kuma (supervision)": """services:
  uptime-kuma:
    image: louislam/uptime-kuma:1
    container_name: uptime-kuma
    restart: unless-stopped
    ports:
      - "3001:3001"
    volumes:
      - /share/Container/uptime-kuma:/app/data
""",
    "Vaultwarden (gestionnaire de mots de passe)": """services:
  vaultwarden:
    image: vaultwarden/server:latest
    container_name: vaultwarden
    restart: unless-stopped
    environment:
      - WEBSOCKET_ENABLED=true
    ports:
      - "8222:80"
    volumes:
      - /share/Container/vaultwarden:/data
""",
    "IT-Tools (boîte à outils dev)": """services:
  it-tools:
    image: corentinth/it-tools:latest
    container_name: it-tools
    restart: unless-stopped
    ports:
      - "8081:80"
""",
    "Glances (monitoring web)": """services:
  glances:
    image: nicolargo/glances:latest
    container_name: glances
    restart: unless-stopped
    pid: host
    ports:
      - "61208:61208"
    environment:
      - GLANCES_OPT=-w
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
""",
    "Jellyfin (serveur multimédia)": """services:
  jellyfin:
    image: jellyfin/jellyfin:latest
    container_name: jellyfin
    restart: unless-stopped
    ports:
      - "8096:8096"
    volumes:
      - /share/Container/jellyfin/config:/config
      - /share/Container/jellyfin/cache:/cache
      - /share/Multimedia:/media:ro
""",
    "docker run (exemple à adapter)": "docker run -d --name mon-conteneur \\\n"
    "  --restart unless-stopped \\\n  -p 8080:80 \\\n"
    "  -v /share/Container/mon-conteneur:/data \\\n  nginx:latest",
}


class DeployPage(BasePage):
    title = "Déployer"
    subtitle = ("Collez une commande docker run ou un fichier docker-compose.yml, ou partez "
                "d'un modèle, puis lancez-le sur le NAS.")

    def build_ui(self):
        self.deploy_btn = self.action("Déployer", self._deploy, kind="primary")

        top = QHBoxLayout()
        top.setSpacing(8)
        self.catalog_combo = QComboBox()
        self.catalog_combo.setAccessibleName("Modèle d'application")
        self.catalog_combo.addItem("Partir d'un modèle…")
        for name in CATALOG:
            self.catalog_combo.addItem(name)
        self.catalog_combo.currentIndexChanged.connect(self._load_template)
        top.addWidget(self.catalog_combo)
        top.addSpacing(16)
        self.name_label = QLabel("Nom du stack")
        top.addWidget(self.name_label)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("uptime-kuma")
        self.name_edit.setAccessibleName("Nom du stack compose")
        self.name_edit.setMaximumWidth(220)
        top.addWidget(self.name_edit)
        top.addStretch()
        self.mode_label = dim_label("", wrap=False)
        top.addWidget(self.mode_label)
        self.layout_root.addLayout(top)

        self.editor = QPlainTextEdit()
        self.editor.setFont(style.mono_font(10))
        self.editor.setPlaceholderText(
            "docker run -d --name …\n\nou\n\nservices:\n  app:\n    image: …")
        self.editor.textChanged.connect(self._update_mode)
        self.layout_root.addWidget(self.editor)
        self.layout_root.addWidget(dim_label(
            "Les stacks compose sont écrits dans le partage Container, un dossier par stack. "
            "Vérifiez ports et volumes avant de déployer.", name="faint"))
        self._update_mode()

    def _load_template(self, index: int):
        if index <= 0:
            return
        name = self.catalog_combo.currentText()
        text = CATALOG.get(name, "")
        self.editor.setPlainText(text)
        if self._detect_mode(text) == "compose":
            self.name_edit.setText(name.split(" ")[0].lower())

    def _detect_mode(self, text: str) -> str:
        return "compose" if "services:" in text else "run"

    def _update_mode(self):
        text = self.editor.toPlainText().strip()
        compose = self._detect_mode(text) == "compose"
        self.mode_label.setText("" if not text else
                                "Format détecté : docker compose" if compose else
                                "Format détecté : docker run")
        self.name_label.setEnabled(compose or not text)
        self.name_edit.setEnabled(compose or not text)
        self.deploy_btn.setEnabled(bool(text))

    def _deploy(self):
        if not self.ensure_connected():
            return
        text = self.editor.toPlainText().strip()
        if not text:
            return
        if self._detect_mode(text) == "compose":
            name = docker.stack_name(self.name_edit.text().strip())
            # Un stack du même nom existe-t-il déjà ? Jamais écrasé sans accord (REL-28).
            run_async(lambda ssh=self.ssh: docker.stack_exists(ssh, name),
                      on_done=lambda existing: self._deploy_compose(name, text, existing),
                      on_error=lambda e: show_error(self, e, "Déploiement"),
                      label="vérification du stack")
        else:
            if not confirm(self, "Déployer le conteneur",
                           "Exécuter cette commande docker run sur le NAS ?", action="Déployer"):
                return
            run_operation(self, "Déploiement (docker run)",
                          lambda on_line, _p, ssh=self.ssh: docker.deploy_run(ssh, text, on_line))

    def _deploy_compose(self, name: str, text: str, existing: str):
        if existing:
            if not confirm(self, "Remplacer le stack",
                           f"Un stack « {name} » existe déjà :\n{existing}\n\n"
                           "Remplacer son fichier docker-compose.yml par celui-ci et relancer "
                           "le stack ? Le fichier actuel sera perdu.",
                           action="Remplacer", danger=True):
                return
        elif not confirm(self, "Déployer le stack",
                         f"Déployer le stack « {name} » ?\n\nLe fichier docker-compose.yml "
                         f"sera écrit dans Container/{name}, puis lancé.", action="Déployer"):
            return
        run_operation(self, f"Déploiement de {name}",
                      lambda on_line, _p, ssh=self.ssh:
                      docker.deploy_compose(ssh, name, text, on_line, overwrite=bool(existing)))

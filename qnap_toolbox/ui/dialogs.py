"""Fenêtres secondaires : Paramètres, À propos, consentement IA, erreur inattendue."""

import platform

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .. import (
    APP_COPYRIGHT,
    APP_NAME,
    TRADEMARK_NOTICE,
    __version__,
    resource_path,
    updates,
)
from ..config import config_dir
from ..logging_setup import log_dir
from ..workers import run_async
from . import style

THEMES = [("system", "Suivre Windows"), ("light", "Clair"), ("dark", "Sombre")]


def open_folder(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class SettingsDialog(QDialog):
    """Réglages persistants de l'application."""

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("Paramètres")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)

        look = QGroupBox("Apparence")
        f = QFormLayout(look)
        self.theme = QComboBox()
        for value, label in THEMES:
            self.theme.addItem(label, value)
        self.theme.setCurrentIndex(max(0, self.theme.findData(config.get("theme", "system"))))
        f.addRow("Thème", self.theme)
        layout.addWidget(look)

        conn = QGroupBox("Connexion")
        f = QFormLayout(conn)
        self.auto_connect = QCheckBox("Se connecter automatiquement au démarrage")
        self.auto_connect.setChecked(bool(config.get("auto_connect")))
        self.auto_reconnect = QCheckBox("Se reconnecter automatiquement après une coupure")
        self.auto_reconnect.setChecked(bool(config.get("auto_reconnect", True)))
        f.addRow(self.auto_connect)
        f.addRow(self.auto_reconnect)
        layout.addWidget(conn)

        behaviour = QGroupBox("Suivi")
        f = QFormLayout(behaviour)
        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setSuffix(" s")
        self.interval.setValue(int(config.get("refresh_interval", 3)))
        self.interval.setToolTip("Rythme des mesures en direct : tuiles de la vue "
                                 "d'ensemble et onglet Ressources des conteneurs.")
        f.addRow("Intervalle des mesures en direct", self.interval)
        self.notify = QCheckBox("Notification Windows à la fin des opérations longues")
        self.notify.setChecked(bool(config.get("notify_on_finish", True)))
        f.addRow(self.notify)
        self.check_updates = QCheckBox("Rechercher les nouvelles versions au démarrage")
        self.check_updates.setChecked(bool(config.get("check_updates", True)))
        self.check_updates.setVisible(updates.enabled())
        f.addRow(self.check_updates)
        layout.addWidget(behaviour)

        data = QGroupBox("Données locales")
        row = QHBoxLayout(data)
        for text, path in (("Dossier de configuration", config_dir()),
                           ("Journaux", log_dir())):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, p=path: open_folder(p))
            row.addWidget(btn)
        row.addStretch()
        layout.addWidget(data)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Enregistrer")
        buttons.button(QDialogButtonBox.Cancel).setText("Annuler")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict:
        return {
            "theme": self.theme.currentData(),
            "auto_connect": self.auto_connect.isChecked(),
            "auto_reconnect": self.auto_reconnect.isChecked(),
            "refresh_interval": self.interval.value(),
            "notify_on_finish": self.notify.isChecked(),
            "check_updates": self.check_updates.isChecked(),
        }


class TextDialog(QDialog):
    """Texte long en lecture seule (journaux, inspection, licences).

    Une seule implémentation pour toute l'application (audit QUA-23) ; détruite à la
    fermeture (audit PERF-21). `end=True` affiche la fin du texte (journaux).
    """

    def __init__(self, title: str, text: str, parent=None, end: bool = False):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.resize(880, 580)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        self.view = QPlainTextEdit(text)
        self.view.setReadOnly(True)
        self.view.setFont(style.mono_font(9.5))
        layout.addWidget(self.view)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("Fermer")
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        if end:
            self.view.moveCursor(QTextCursor.End)


def _read_resource(name: str) -> str:
    try:
        return resource_path(name).read_text(encoding="utf-8")
    except OSError:
        return f"(fichier {name} introuvable dans cette installation)"


class AboutDialog(QDialog):
    def __init__(self, window_icon, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"À propos de {APP_NAME}")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(window_icon.pixmap(64, 64))
        head.addWidget(logo, 0, Qt.AlignTop)
        text = QVBoxLayout()
        name = QLabel(APP_NAME)
        name.setObjectName("pageTitle")
        text.addWidget(name)
        for line in (f"Version {__version__}", APP_COPYRIGHT,
                     "Administration d'un NAS QNAP via SSH."):
            label = QLabel(line)
            label.setObjectName("dim")
            text.addWidget(label)
        head.addLayout(text, 1)
        layout.addLayout(head)
        notice = QLabel(TRADEMARK_NOTICE)
        notice.setObjectName("dim")
        notice.setWordWrap(True)
        layout.addWidget(notice)

        row = QHBoxLayout()
        for label, resource, title in (("Licence", "LICENSE", "Licence"),
                                       ("Composants tiers", "THIRD-PARTY-NOTICES.md",
                                        "Composants tiers et licences"),
                                       ("Confidentialité", "PRIVACY.md",
                                        "Politique de confidentialité")):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, r=resource, t=title:
                                TextDialog(t, _read_resource(r), self).exec())
            row.addWidget(btn)
        self.update_btn = QPushButton("Rechercher une mise à jour")
        self.update_btn.setVisible(updates.enabled())
        self.update_btn.clicked.connect(self._check_update)
        row.addWidget(self.update_btn)
        row.addStretch()
        layout.addLayout(row)
        self.update_label = QLabel("")
        self.update_label.setOpenExternalLinks(True)
        layout.addWidget(self.update_label)

        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("Fermer")
        close.rejected.connect(self.reject)
        layout.addWidget(close)

    def _check_update(self):
        self.update_label.setText("Recherche en cours…")

        def done(info):
            if info["newer"]:
                self.update_label.setText(
                    f"Version {info['version']} disponible — "
                    f"<a href=\"{info['url']}\">télécharger</a>")
            else:
                self.update_label.setText("Vous utilisez la dernière version.")

        run_async(updates.check_latest, on_done=done,
                  on_error=lambda e: self.update_label.setText(f"Vérification impossible : {e}"),
                  label="recherche de mise à jour")


AI_PROVIDERS = {
    "claude": ("Anthropic (Claude)", "https://www.anthropic.com/legal/privacy"),
    "gemini": ("Google (Gemini)", "https://policies.google.com/privacy"),
}


def ai_consent(parent, provider: str) -> bool:
    """Information et consentement avant le premier envoi de données à un service d'IA."""
    name, url = AI_PROVIDERS.get(provider, (provider, ""))
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Information)
    box.setWindowTitle("Assistant IA — vos données")
    box.setTextFormat(Qt.RichText)
    box.setText(
        f"<b>L'assistant envoie des informations sur votre NAS à {name}.</b>")
    box.setInformativeText(
        "Pour répondre, l'assistant transmet votre question et les données qu'il "
        "consulte : état du système, volumes, noms et images de conteneurs, ports "
        "ouverts, extraits de journaux. Vos identifiants de connexion ne sont jamais "
        "transmis, et l'assistant se voit refuser la lecture des fichiers de "
        "configuration, clés et fichiers compose du NAS. Un journal ou un nom de "
        "conteneur peut néanmoins contenir une donnée que vous jugez sensible.<br><br>"
        f"Ces données sont traitées selon la <a href=\"{url}\">politique de "
        f"confidentialité de {name}</a>, avec votre propre clé API. QNAP-Toolbox "
        "ne collecte rien.<br><br>Acceptez-vous cet envoi ?")
    yes = box.addButton("J'accepte", QMessageBox.AcceptRole)
    box.addButton("Annuler", QMessageBox.RejectRole)
    box.exec()
    return box.clickedButton() is yes


def show_crash(details: str, parent=None):
    """Erreur inattendue : message clair, rapport copiable, accès aux journaux."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle(f"{APP_NAME} — erreur inattendue")
    box.setText("Une erreur inattendue s'est produite.")
    box.setInformativeText(
        "L'application peut continuer, mais l'opération en cours a été interrompue. "
        "Le détail a été enregistré dans le journal ; vous pouvez le copier pour le "
        "joindre à un signalement.")
    report = (f"{APP_NAME} {__version__} — {platform.platform()} — Python "
              f"{platform.python_version()}\n\n{details}")
    box.setDetailedText(report)
    copy = box.addButton("Copier le rapport", QMessageBox.ActionRole)
    logs = box.addButton("Ouvrir les journaux", QMessageBox.ActionRole)
    box.addButton("Fermer", QMessageBox.RejectRole)
    box.exec()
    if box.clickedButton() is copy:
        QApplication.clipboard().setText(report)
    elif box.clickedButton() is logs:
        open_folder(log_dir())

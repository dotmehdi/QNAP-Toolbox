"""Fenêtre de connexion SSH avec mémorisation des identifiants."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..ssh_client import SSHClient, forget_host_key, known_fingerprint
from ..workers import run_async
from . import style
from .widgets import confirm, notify


class ConnectionDialog(QDialog):
    """Saisie des paramètres + test de connexion. self.ssh est prêt si accepté."""

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.ssh: SSHClient | None = None
        self.setWindowTitle("Connexion au serveur QNAP")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(14)
        title = QLabel("Connexion au NAS")
        title.setObjectName("emptyTitle")
        layout.addWidget(title)
        intro = QLabel("Connexion SSH avec un compte du groupe administrators.")
        intro.setObjectName("dim")
        layout.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(10)

        self.host_edit = QLineEdit(config.get("host"))
        self.host_edit.setPlaceholderText("ex : 192.168.1.10 ou nas.local")
        form.addRow("Adresse du NAS", self.host_edit)

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(int(config.get("port", 22)))
        form.addRow("Port SSH", self.port_spin)

        self.user_edit = QLineEdit(config.get("username"))
        form.addRow("Utilisateur", self.user_edit)

        self.password_edit = QLineEdit(config.get_password())
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setToolTip("Mot de passe du compte : authentification sans clé, "
                                      "et élévation sudo (facultatif avec une clé).")
        form.addRow("Mot de passe", self.password_edit)

        key_row = QHBoxLayout()
        self.key_edit = QLineEdit(config.get("key_path"))
        self.key_edit.setPlaceholderText("Facultatif — clé privée OpenSSH")
        browse = QPushButton("…")
        browse.setFixedWidth(34)
        browse.setAccessibleName("Choisir une clé privée")
        browse.clicked.connect(self._browse_key)
        key_row.addWidget(self.key_edit)
        key_row.addWidget(browse)
        form.addRow("Clé privée", key_row)

        # Phrase secrète de la clé, distincte du mot de passe : elle déchiffre la clé sur ce
        # PC et n'est jamais envoyée au NAS (audit SEC-23). Visible seulement avec une clé.
        self.passphrase_edit = QLineEdit(config.get_passphrase())
        self.passphrase_edit.setEchoMode(QLineEdit.Password)
        self.passphrase_edit.setPlaceholderText("Si la clé est protégée")
        self.passphrase_label = QLabel("Phrase secrète de la clé")
        form.addRow(self.passphrase_label, self.passphrase_edit)
        self.key_edit.textChanged.connect(self._sync_passphrase_row)
        self._sync_passphrase_row()

        self.remember_check = QCheckBox("Mémoriser le mot de passe (coffre Windows)")
        self.remember_check.setChecked(bool(config.get("remember_password")))
        form.addRow("", self.remember_check)

        self.auto_check = QCheckBox("Connexion automatique au démarrage")
        self.auto_check.setChecked(bool(config.get("auto_connect")))
        form.addRow("", self.auto_check)

        layout.addLayout(form)

        self.fp_label = QLabel("")
        self.fp_label.setObjectName("faint")
        self.fp_label.setWordWrap(True)
        self.fp_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.fp_label)
        self.host_edit.editingFinished.connect(self._show_known_fingerprint)
        self.port_spin.valueChanged.connect(lambda *_: self._show_known_fingerprint())
        self._show_known_fingerprint()

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        self.forget_btn = QPushButton("Oublier la clé d'hôte")
        self.forget_btn.setObjectName("danger")
        self.forget_btn.setToolTip("À utiliser uniquement si le NAS a été réinstallé "
                                   "ou réinitialisé (changement d'identité attendu).")
        self.forget_btn.clicked.connect(self._forget_key)
        self.forget_btn.setVisible(False)
        buttons.addWidget(self.forget_btn)
        buttons.addStretch()
        cancel = QPushButton("Annuler")
        cancel.clicked.connect(self.reject)
        self.connect_btn = QPushButton("Se connecter")
        self.connect_btn.setObjectName("primary")
        self.connect_btn.setDefault(True)
        self.connect_btn.clicked.connect(self._connect)
        buttons.addWidget(cancel)
        buttons.addWidget(self.connect_btn)
        layout.addLayout(buttons)

    def _browse_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choisir une clé privée")
        if path:
            self.key_edit.setText(path)

    def _sync_passphrase_row(self, *_):
        has_key = bool(self.key_edit.text().strip())
        self.passphrase_label.setVisible(has_key)
        self.passphrase_edit.setVisible(has_key)

    def _show_known_fingerprint(self):
        host = self.host_edit.text().strip()
        fp = known_fingerprint(host, self.port_spin.value()) if host else ""
        self.fp_label.setText(f"Clé d'hôte mémorisée : {fp}" if fp else
                              "Aucune clé d'hôte mémorisée : elle sera enregistrée "
                              "à la première connexion (TOFU).")
        if hasattr(self, "forget_btn") and not fp:
            self.forget_btn.setVisible(False)

    def _forget_key(self):
        host, port = self.host_edit.text().strip(), self.port_spin.value()
        if not confirm(self, "Oublier la clé d'hôte",
                       f"Oublier l'identité mémorisée de {host}:{port} ?\n\n"
                       "Ne le faites que si vous savez pourquoi elle a changé "
                       "(réinstallation du NAS…). La nouvelle clé sera mémorisée "
                       "à la prochaine connexion."):
            return
        forget_host_key(host, port)
        self.forget_btn.setVisible(False)
        self._show_known_fingerprint()
        self._set_status("Clé oubliée. Vous pouvez vous reconnecter.", "warn")

    def _set_status(self, text: str, tone: str):
        self.status_label.setText(text)
        style.set_tone(self.status_label, tone)

    def _connect(self):
        host = self.host_edit.text().strip()
        if not host:
            self._set_status("Renseignez l'adresse du NAS.", "warn")
            return
        self.connect_btn.setEnabled(False)
        self._set_status("Connexion en cours…", "neutral")

        port = self.port_spin.value()
        user = self.user_edit.text().strip()
        password = self.password_edit.text()
        key_path = self.key_edit.text().strip()
        passphrase = self.passphrase_edit.text() if key_path else ""

        def do_connect():
            ssh = SSHClient()
            ssh.connect(host, port, user, password=password, key_path=key_path,
                        passphrase=passphrase)
            ssh.run("true", timeout=10)
            return ssh

        run_async(do_connect, on_done=self._on_connected, on_error=self._on_error,
                  label="connexion")

    def _on_connected(self, ssh):
        if not self.isVisible():
            # Fenêtre annulée pendant la tentative : ne rien garder (audit REL-27).
            ssh.close()
            return
        self.ssh = ssh
        self.config.set("host", self.host_edit.text().strip())
        self.config.set("port", self.port_spin.value())
        self.config.set("username", self.user_edit.text().strip())
        self.config.set("key_path", self.key_edit.text().strip())
        self.config.set("remember_password", self.remember_check.isChecked())
        self.config.set("auto_connect", self.auto_check.isChecked())
        self.config.save()
        if self.remember_check.isChecked():
            kept = self.config.set_password(self.password_edit.text())
            kept &= self.config.set_passphrase(
                self.passphrase_edit.text() if self.key_edit.text().strip() else "")
            if not kept:
                notify("Le coffre Windows est indisponible : le mot de passe ne sera "
                       "conservé que pendant cette session (jamais écrit sur disque).",
                       "Mot de passe non mémorisé", "warn")
        else:
            self.config.clear_password()
            self.config.clear_passphrase()
        self.accept()

    def _on_error(self, message: str):
        self.connect_btn.setEnabled(True)
        self._set_status(message, "error")
        # Identité du serveur changée : proposer l'action de récupération explicite
        self.forget_btn.setVisible("identité SSH" in message)

"""Alimentation : redémarrage, extinction, Wake-on-LAN, test de disponibilité."""

import socket

from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
)

from ...qnap import system
from ...ssh_client import SSHError
from ...wol import send_magic_packet
from ...workers import run_async
from .. import style
from ..widgets import confirm, dim_label, show_error
from . import BasePage


class PowerPage(BasePage):
    title = "Alimentation"
    subtitle = "Redémarrez ou éteignez le NAS, et rallumez-le à distance par le réseau."
    needs_connection = False      # le réveil réseau (Wake-on-LAN) fonctionne NAS éteint

    def build_ui(self):
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)

        wol_group = QGroupBox("Réveil à distance (Wake-on-LAN)")
        wol_form = QFormLayout(wol_group)
        wol_form.setSpacing(10)
        wol_form.addRow(dim_label("Fonctionne NAS éteint, sans connexion SSH. Activez-le une "
                                  "fois sur le NAS : Panneau de configuration ▸ Système ▸ "
                                  "Matériel ▸ « Activer Wake-on-LAN »."))
        self.mac_edit = QLineEdit(self.app.config.get("mac_address"))
        self.mac_edit.setFont(style.mono_font(10))
        self.mac_edit.setPlaceholderText("aa:bb:cc:dd:ee:ff — détectée à la connexion")
        wol_form.addRow("Adresse MAC du NAS", self.mac_edit)
        self.broadcast_edit = QLineEdit(self.app.config.get("wol_broadcast"))
        self.broadcast_edit.setFont(style.mono_font(10))
        wol_form.addRow("Adresse de diffusion", self.broadcast_edit)
        wol_row = QHBoxLayout()
        wol_btn = QPushButton("Réveiller le NAS")
        wol_btn.setObjectName("primary")
        wol_btn.clicked.connect(self._wake)
        ping_btn = QPushButton("Tester la disponibilité")
        ping_btn.setToolTip("Vérifie que le port SSH du NAS répond")
        ping_btn.clicked.connect(self._check_alive)
        wol_row.addWidget(wol_btn)
        wol_row.addWidget(ping_btn)
        wol_row.addStretch()
        wol_form.addRow("", wol_row)
        self.layout_root.addWidget(wol_group)

        power_group = QGroupBox("Redémarrage et extinction")
        power_layout = QHBoxLayout(power_group)
        power_layout.setSpacing(8)
        reboot_btn = QPushButton("Redémarrer le NAS…")
        reboot_btn.clicked.connect(self.reboot)
        shutdown_btn = QPushButton("Éteindre le NAS…")
        shutdown_btn.setObjectName("danger")
        shutdown_btn.clicked.connect(self.shutdown)
        power_layout.addWidget(dim_label("Connexion SSH requise. Tous les services du NAS "
                                         "sont arrêtés."), 1)
        power_layout.addWidget(reboot_btn)
        power_layout.addWidget(shutdown_btn)
        self.layout_root.addWidget(power_group)

        self.layout_root.addWidget(self.status_label)
        self.layout_root.addStretch()

    def refresh(self):
        mac = self.app.config.get("mac_address")
        if mac and not self.mac_edit.text().strip():
            self.mac_edit.setText(mac)

    def on_show(self):
        super().on_show()
        self.refresh()

    def _set_status(self, text: str, tone: str = ""):
        self.status_label.setText(text)
        style.set_tone(self.status_label, tone)

    def shutdown(self):
        if not self.ensure_connected():
            return
        if not confirm(self, "Éteindre le NAS",
                       "Éteindre le NAS maintenant ?\n\nTous les services seront arrêtés. "
                       "Vous pourrez le rallumer par Wake-on-LAN si la fonction est activée.",
                       action="Éteindre", danger=True):
            return
        self._power(system.shutdown, "Extinction")

    def reboot(self):
        if not self.ensure_connected():
            return
        if not confirm(self, "Redémarrer le NAS",
                       "Redémarrer le NAS maintenant ?\n\nLes services seront indisponibles "
                       "quelques minutes.", action="Redémarrer"):
            return
        self._power(system.reboot, "Redémarrage")

    def _power(self, action, name: str):
        """Lance l'arrêt / redémarrage, suivi dans le centre de tâches.

        La liaison SSH tombe souvent pendant l'arrêt : c'est attendu, donc un succès.
        Seul un refus explicite du NAS (code de retour non nul) est un échec.
        """
        def run(ssh=self.ssh):
            try:
                return action(ssh).ok
            except SSHError:
                return True

        def done(ok):
            if ok:
                self._after_power(f"{name} demandé(e).")
            else:
                self._set_status(f"{name} refusé(e) par le NAS : droits root ou sudo "
                                 "nécessaires.", "error")

        run_async(run, on_done=done,
                  on_error=lambda e: self._set_status(f"{name} impossible : {e}", "error"),
                  label=f"{name} du NAS", track=True)

    def _after_power(self, message: str):
        # La connexion SSH va tomber : on la ferme proprement côté client.
        self._set_status(f"{message} La connexion a été fermée.", "warn")
        self.app.disconnect_ssh()

    def _wake(self):
        mac = self.mac_edit.text().strip()
        if not mac:
            show_error(self, "Renseignez l'adresse MAC du NAS (étiquette du NAS, ou détectée "
                             "automatiquement à la connexion).")
            return
        broadcast = self.broadcast_edit.text().strip() or "255.255.255.255"
        try:
            send_magic_packet(mac, broadcast)
        except (ValueError, OSError) as e:          # audit REL-29
            show_error(self, str(e), "Wake-on-LAN impossible")
            return
        self.app.config.set("mac_address", mac)
        self.app.config.set("wol_broadcast", broadcast)
        self.app.config.save()
        self._set_status(f"Paquet magique envoyé à {mac} via {broadcast}. Le démarrage du "
                         "NAS prend en général 2 à 5 minutes.", "ok")

    def _check_alive(self):
        host = self.app.config.get("host")
        port = int(self.app.config.get("port", 22))
        if not host:
            show_error(self, "Aucune adresse de NAS configurée.")
            return
        self._set_status(f"Test de {host}:{port}…")

        def check():
            with socket.create_connection((host, port), timeout=4):
                return True

        run_async(check,
                  on_done=lambda _: self._set_status(
                      f"{host}:{port} répond : le NAS est en ligne.", "ok"),
                  on_error=lambda e: self._set_status(
                      f"{host}:{port} ne répond pas : NAS éteint ou en cours de démarrage.",
                      "error"),
                  label="test de disponibilité")

"""Plex Media Server : état, contrôles de sécurité, mise à jour EN PLACE.

La mise à jour ne passe plus par `qpkg_cli -m` (qui réinstallait Plex à neuf sur le
volume par défaut) : voir `qnap.plex.update_in_place`.
"""

import os
import tempfile
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QVBoxLayout,
)

from ...qnap import plex, qpkg
from ...workers import run_async
from ..widgets import (
    Banner,
    DropZone,
    KeyValueList,
    SectionTitle,
    StatusDot,
    confirm,
    dim_label,
    run_operation,
    show_error,
)
from . import BasePage


class PlexPage(BasePage):
    title = "Plex Media Server"
    subtitle = ("Mise à jour de Plex sur place : bibliothèques, réglages et identité du "
                "serveur sont conservés et vérifiés.")

    def build_ui(self):
        self.info: dict = {}
        self.latest: dict = {}
        self.pre: dict = {}

        service = self.action("Service  ▾", lambda: None)
        menu = QMenu(service)
        for text, action in (("Démarrer", "start"), ("Arrêter", "stop"),
                             ("Redémarrer", "restart")):
            menu.addAction(text, lambda a=action: self._service_action(a))
        service.setMenu(menu)
        self.action("Actualiser", self.refresh)
        self.update_btn = self.action("Mettre à jour", self._update_from_plex, kind="primary")
        self.update_btn.setEnabled(False)

        self.banner = Banner()
        self.banner.set_state("neutral", "Lecture de l'état de Plex…")
        self.layout_root.addWidget(self.banner)

        row = QHBoxLayout()
        row.setSpacing(12)
        details = QFrame()
        details.setObjectName("card")
        d = QVBoxLayout(details)
        d.setContentsMargins(18, 16, 18, 18)
        d.setSpacing(14)
        d.addWidget(SectionTitle("Installation"))
        self.facts = KeyValueList([
            ("version", "Version installée"), ("latest", "Dernière version"),
            ("running", "Service"), ("machine_id", "Identité du serveur"),
            ("path", "Emplacement"),
        ])
        d.addWidget(self.facts)
        d.addStretch()
        row.addWidget(details, 1)

        checks = QFrame()
        checks.setObjectName("card")
        c = QVBoxLayout(checks)
        c.setContentsMargins(18, 16, 18, 18)
        c.setSpacing(12)
        c.addWidget(SectionTitle("Contrôles avant mise à jour"))
        self.checks_box = QGridLayout()
        self.checks_box.setHorizontalSpacing(10)
        self.checks_box.setVerticalSpacing(8)
        self.checks_box.setColumnStretch(1, 1)
        c.addLayout(self.checks_box)
        c.addStretch()
        self.full_check = QCheckBox("Sauvegarde complète du dossier Plex avant la mise à jour")
        self.full_check.setToolTip("Copie intégrale (données + programmes actuels) sur le "
                                   "même volume, Plex arrêté pendant la copie.")
        self.full_check.setChecked(True)
        c.addWidget(self.full_check)
        row.addWidget(checks, 1)
        self.layout_root.addLayout(row)

        self.layout_root.addWidget(dim_label(
            "La mise à jour remplace uniquement les programmes de Plex, à leur emplacement "
            "actuel. Réglages et identité sont sauvegardés avant, puis l'identité du serveur "
            "est vérifiée après coup.", name="faint"))
        drop = DropZone("Ou déposez ici un paquet Plex (.qpkg) téléchargé manuellement")
        drop.file_dropped.connect(self._update_from_file)
        self.layout_root.addWidget(drop)
        self.layout_root.addStretch()

    # ---- Lecture de l'état ----
    def refresh(self):
        if not self.app.is_connected:
            return

        def load(ssh=self.ssh):
            info = plex.get_plex_info(ssh)
            pre = plex.preflight(ssh) if info["installed"] else {}
            try:
                latest = plex.fetch_latest_plex(plex.nas_build(ssh))
            except Exception as e:
                latest = {"error": str(e)}
            return info, pre, latest

        run_async(load, on_done=self._fill, on_error=lambda e: show_error(self, e, "Plex"),
                  label="état de Plex")

    def _fill_checks(self, checks: list[dict]):
        while self.checks_box.count():
            item = self.checks_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for row, check in enumerate(checks):
            dot = StatusDot(8, "ok" if check["ok"] else "error")
            label = QLabel(check["label"])
            label.setWordWrap(True)
            detail = dim_label(check["detail"], wrap=False, name="faint")
            self.checks_box.addWidget(dot, row, 0)
            self.checks_box.addWidget(label, row, 1)
            self.checks_box.addWidget(detail, row, 2)
        if not checks:
            self.checks_box.addWidget(dim_label("Aucun contrôle disponible."), 0, 1)

    def _fill(self, payload):
        self.info, self.pre, self.latest = payload
        info, pre, latest = payload
        if not info["installed"]:
            self.banner.set_state("neutral", "Plex n'est pas installé sur ce NAS",
                                  "Installez-le depuis l'App Center de QTS.")
            self.update_btn.setEnabled(False)
            self._fill_checks([])
            return
        installed = info["server_version"] or info["qpkg_version"]
        running = info["running"]
        self.facts.set("version", installed)
        self.facts.set("running", "En cours d'exécution" if running else "Arrêté",
                       "ok" if running else "error")
        mid = pre.get("machine_id") or ""
        self.facts.set("machine_id", f"{mid[:16]}…" if mid else "—")
        self.facts.set("path", pre.get("install_path") or info["install_path"])

        newer = False
        if latest.get("error"):
            self.facts.set("latest", "Indisponible (plex.tv injoignable)", "warn")
            self.facts.values["latest"].setToolTip(latest["error"])
        else:
            newer = plex.version_is_newer(latest["version"], installed)
            self.facts.set("latest", latest["version"], "warn" if newer else "")

        self._fill_checks(pre.get("checks", []))
        safe = bool(pre.get("ok"))
        if not running:
            tone, title = "error", "Plex est arrêté"
        elif newer:
            tone, title = "warn", f"Mise à jour {latest.get('short_version', '')} disponible"
        else:
            tone, title = "ok", "Plex est à jour et fonctionne"
        detail = ("Tous les contrôles sont satisfaits." if safe else
                  "Un contrôle préalable a échoué : la mise à jour est bloquée par sécurité.")
        self.banner.set_state(tone, title, detail)
        self.update_btn.setEnabled(bool(newer and safe))
        self.update_btn.setText(f"Mettre à jour vers {latest.get('short_version', '')}"
                                if newer else "Mettre à jour")

    def _service_action(self, action: str):
        app = self.info.get("qpkg")
        if not app:
            show_error(self, "Plex n'est pas détecté sur ce NAS.")
            return
        labels = {"start": "Démarrage", "stop": "Arrêt", "restart": "Redémarrage"}
        run_async(lambda ssh=self.ssh: qpkg.qpkg_action(ssh, app, action),
                  on_done=lambda _: self.refresh(),
                  on_error=lambda e: show_error(self, e),
                  label=f"{labels[action]} de Plex", track=True)

    # ---- Mise à jour en place ----
    def _confirm(self, version: str, source: str) -> bool:
        return confirm(
            self, "Mettre à jour Plex",
            f"Mettre à jour Plex vers {version} ({source}) ?\n\n"
            f"• Emplacement conservé : {self.pre.get('install_path', '?')}\n"
            "• Réglages et identité sauvegardés avant l'opération\n"
            + ("• Sauvegarde complète du dossier Plex (arrêt prolongé de quelques minutes)\n"
               if self.full_check.isChecked() else "")
            + "• Plex est arrêté pendant 1 à 3 minutes puis redémarré\n"
            "• Vérification finale : même emplacement, même identité de serveur",
            action="Mettre à jour")

    def _run_update(self, title: str, prepare, cleanup: bool = False):
        """`prepare(on_line, progress)` renvoie le chemin local du paquet à installer ;
        `cleanup=True` supprime ce fichier après l'opération (paquet téléchargé dans le
        dossier temporaire : audit QUA-26)."""
        full = self.full_check.isChecked()

        def work(on_line, progress, ssh=self.ssh):
            path = prepare(on_line, progress)
            try:
                return plex.update_in_place(ssh, path, on_line, progress=progress, full=full)
            finally:
                if cleanup:
                    try:
                        os.remove(path)
                    except OSError:
                        pass

        run_operation(self, title, work, after=lambda _ok: self.refresh())

    def _update_from_plex(self):
        latest = dict(self.latest)
        if not latest.get("url") or not self._confirm(latest["version"], "plex.tv"):
            return

        def prepare(on_line, progress):
            dest = str(Path(tempfile.gettempdir()) / latest["url"].split("/")[-1].split("?")[0])
            on_line(f"Téléchargement depuis plex.tv…\n{latest['url']}")
            plex.download_plex(latest["url"], dest, progress=progress,
                               checksum=latest.get("checksum", ""))
            on_line("✔ Téléchargement terminé — empreinte SHA-1 publiée par plex.tv vérifiée")
            return dest

        self._run_update(f"Mise à jour de Plex vers {latest['short_version']}", prepare,
                         cleanup=True)

    def _update_from_file(self, path: str):
        if not self.ensure_connected():
            return
        try:
            pkg = plex.read_package(path)
        except ValueError as e:
            show_error(self, str(e), "Paquet refusé")
            return
        if pkg["name"] != plex.PLEX_NAME:
            show_error(self, f"Ce paquet n'est pas Plex Media Server ({pkg['name'] or '?'}).",
                       "Paquet refusé")
            return
        if not self.pre.get("ok"):
            show_error(self, "Les contrôles avant mise à jour ne sont pas satisfaits.",
                       "Mise à jour impossible")
            return
        if not self._confirm(pkg["version"], "fichier local, non vérifié par plex.tv"):
            return
        self._run_update(f"Mise à jour de Plex vers {pkg['version']} (fichier)",
                         lambda on_line, progress: path)

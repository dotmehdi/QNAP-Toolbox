"""Applications QPKG : liste, actions, mises à jour, installation par fichier."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QTableWidget, QTableWidgetItem

from ...qnap import qpkg
from ...qnap.plex import read_package
from ...workers import run_async
from ..widgets import (
    DropZone,
    SelectionBar,
    confirm,
    fit_columns,
    mono_item,
    run_operation,
    setup_table,
    show_error,
    show_info,
    status_item,
)
from . import BasePage


def package_name(path: str, installed: list[dict]) -> str:
    """Nom interne de l'application visée par un `.qpkg`.

    Lu dans l'en-tête du paquet (audit REL-21) : se fier au nom du fichier laissait passer
    `plex-1.43-x86_64.qpkg` sans le garde-fou anti-relocalisation. Le nom de fichier ne
    sert plus que de repli pour un paquet à l'en-tête illisible.
    """
    try:
        name = read_package(path)["name"]
    except ValueError:
        name = ""
    if name:
        return name
    stem = Path(path).name.lower()
    names = [a["name"] for a in installed if stem.startswith(a["name"].lower())]
    return max(names, key=len) if names else ""


class AppsPage(BasePage):
    title = "Installées"
    subtitle = "Les applications QPKG du NAS : état, mises à jour de l'App Center, installation."

    def build_ui(self):
        self.apps: list[dict] = []
        self.updates: dict[str, str] = {}
        self.action("Vérifier les mises à jour", self._check_updates,
                    tip="Compare les versions au catalogue de l'App Center")
        self.action("Actualiser", self.refresh)

        self.bar = SelectionBar()
        self.count_label, self.selection = self.bar.summary, self.bar.selection
        self.selected_name = self.bar.name
        self.start_btn = self.bar.add_button(
            "Démarrer", lambda: self._on_selected(self._action, "start"))
        self.stop_btn = self.bar.add_button(
            "Arrêter", lambda: self._on_selected(self._action, "stop"))
        self.restart_btn = self.bar.add_button(
            "Redémarrer", lambda: self._on_selected(self._action, "restart"))
        self.update_btn = self.bar.add_button(
            "Mettre à jour…", lambda: self._on_selected(self._update_from_store))
        self.more_btn = self.bar.add_button("Plus  ▾", self._show_more)
        self.layout_root.addWidget(self.bar)

        self.table = QTableWidget()
        setup_table(self.table, ["Application", "Version", "Mise à jour", "Démarrage",
                                 "Nom interne", "Emplacement"], status_cols=(2, 3))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.layout_root.addWidget(self.table)

        drop = DropZone("Déposez un fichier .qpkg ici pour l'installer ou le mettre à jour")
        drop.file_dropped.connect(self._install_file)
        self.layout_root.addWidget(drop)

    def refresh(self):
        if not self.app.is_connected:
            return
        run_async(lambda ssh=self.ssh: qpkg.list_qpkgs(ssh),
                  on_done=self._fill, on_error=lambda e: show_error(self, e, "Applications"),
                  label="applications QPKG")

    def _fill(self, apps: list[dict]):
        selected = (self._selected() or {}).get("name")
        self.table.clearSelection()   # sinon la ligne N désigne une autre application
        self.apps = apps
        self.table.setRowCount(len(apps))
        for row, app in enumerate(apps):
            self.table.setItem(row, 0, QTableWidgetItem(app["display_name"]))
            self.table.setItem(row, 1, mono_item(app["version"]))
            latest = self.updates.get(app["name"], "")
            self.table.setItem(row, 2, status_item(f"Version {latest}" if latest else "",
                                                   "warn"))
            self.table.setItem(row, 3, status_item(
                "Activée" if app["enabled"] else "Désactivée",
                "ok" if app["enabled"] else "neutral"))
            self.table.setItem(row, 4, mono_item(app["name"]))
            self.table.setItem(row, 5, mono_item(app["install_path"]))
            if app["name"] == selected:
                self.table.selectRow(row)
        fit_columns(self.table, 320)
        n = len(apps)
        text = f"{n} application{'s' if n > 1 else ''}"
        if self.updates:
            text += f" · {len(self.updates)} mise(s) à jour disponible(s)"
        self.count_label.setText(text)

    def _selected(self) -> dict | None:
        model = self.table.selectionModel()
        rows = model.selectedRows() if model else []
        if not rows:
            return None
        row = rows[0].row()
        return self.apps[row] if 0 <= row < len(self.apps) else None

    def _on_selected(self, fn, *args):
        app = self._selected()
        if app is not None:
            fn(app, *args)

    def _on_selection(self):
        app = self._selected()
        self.bar.set_selected(app["display_name"] if app else None)
        if app is not None:
            self.update_btn.setText(f"Mettre à jour vers {self.updates[app['name']]}…"
                                    if app["name"] in self.updates else "Réinstaller…")

    def _menu(self, app: dict, full: bool) -> QMenu:
        menu = QMenu(self)
        if full:
            menu.addAction("Démarrer", lambda: self._action(app, "start"))
            menu.addAction("Arrêter", lambda: self._action(app, "stop"))
            menu.addAction("Redémarrer", lambda: self._action(app, "restart"))
            menu.addSeparator()
        if app["enabled"]:
            menu.addAction("Désactiver au démarrage du NAS", lambda: self._action(app, "disable"))
        else:
            menu.addAction("Activer au démarrage du NAS", lambda: self._action(app, "enable"))
        if full:
            menu.addAction("Mettre à jour depuis l'App Center…",
                           lambda: self._update_from_store(app))
        menu.addSeparator()
        menu.addAction("Désinstaller…", lambda: self._remove(app))
        return menu

    def _show_more(self):
        app = self._selected()
        if app is not None:
            self._menu(app, False).exec(self.more_btn.mapToGlobal(self.more_btn.rect().bottomLeft()))

    def _context_menu(self, pos):
        app = self._selected()
        if app is not None:
            self._menu(app, True).exec(self.table.viewport().mapToGlobal(pos))

    def _action(self, app: dict, action: str):
        labels = {"start": "Démarrage", "stop": "Arrêt", "restart": "Redémarrage",
                  "enable": "Activation", "disable": "Désactivation"}
        run_async(lambda ssh=self.ssh: qpkg.qpkg_action(ssh, app, action),
                  on_done=lambda _: (show_info(
                      self, f"{labels[action]} de {app['display_name']} effectué."),
                      self.refresh()),
                  on_error=lambda e: show_error(self, e),
                  label=f"{labels[action]} de {app['display_name']}", track=True)

    def _check_updates(self):
        if not self.ensure_connected():
            return
        if not self.apps:
            show_info(self, "La liste des applications n'est pas encore chargée.")
            return

        def check(ssh=self.ssh, apps=self.apps):
            return qpkg.check_store_updates(ssh, apps)

        run_async(check, on_done=self._on_updates,
                  on_error=lambda e: show_error(self, e, "Vérification impossible"),
                  label="Vérification des mises à jour App Center", track=True)

    def _on_updates(self, updates: dict):
        self.updates = updates
        self._fill(self.apps)
        if updates:
            names = ", ".join(f"{n} {v}" for n, v in updates.items())
            show_info(self, f"Disponibles : {names}. Sélectionnez l'application pour la "
                            "mettre à jour.", "Mises à jour")
        else:
            show_info(self, "Toutes les applications sont à jour.", "Mises à jour")

    def _update_from_store(self, app: dict):
        if not confirm(self, "Mettre à jour l'application",
                       f"Mettre à jour {app['display_name']} depuis l'App Center ?",
                       action="Mettre à jour"):
            return
        run_operation(self, f"Mise à jour de {app['display_name']}",
                      lambda on_line, _p, ssh=self.ssh:
                      qpkg.update_from_store(ssh, app["name"], on_line),
                      after=lambda _ok: self.refresh())

    def _remove(self, app: dict):
        if not confirm(self, "Désinstaller l'application",
                       f"Désinstaller définitivement {app['display_name']} ?\n\n"
                       "Cette action est irréversible.", action="Désinstaller", danger=True):
            return
        run_operation(self, f"Désinstallation de {app['display_name']}",
                      lambda on_line, _p, ssh=self.ssh:
                      qpkg.remove_qpkg(ssh, app["name"], on_line),
                      after=lambda _ok: self.refresh())

    def _install_file(self, path: str):
        if not self.ensure_connected():
            return
        # Paquet correspondant à une application déjà installée : son nom active le
        # garde-fou de relocalisation (audit SEC-03 / REL-21).
        wait_name = package_name(path, self.apps)
        prev = next((a["version"] for a in self.apps if a["name"] == wait_name), "")
        what = (f"Mettre à jour {wait_name} (version {prev}) avec ce paquet ?" if prev else
                "Installer ce paquet sur le NAS ?")
        if not confirm(self, "Installer un paquet", f"{what}\n\n{path}", action="Installer"):
            return
        run_operation(self, f"Installation de {Path(path).name}",
                      lambda on_line, progress, ssh=self.ssh: qpkg.install_qpkg_file(
                          ssh, path, on_line, progress=progress,
                          wait_name=wait_name, prev_version=prev),
                      after=lambda _ok: self.refresh())

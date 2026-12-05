"""Conteneurs Docker (Container Station) : liste, actions, mise à jour, édition.

v6 : les actions ne sont plus cachées dans un clic droit. Sélectionner un conteneur
affiche une barre d'actions contextuelle au-dessus de la liste (le menu contextuel et le
double-clic restent disponibles pour les habitués).
"""

import json
import re
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QMenu,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...qnap import docker, registry
from ...workers import run_async
from .. import icons, style
from ..dialogs import TextDialog
from ..widgets import (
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

STATE_LABELS = {
    "running": ("Actif", "ok"), "exited": ("Arrêté", "neutral"),
    "paused": ("En pause", "warn"), "restarting": ("Redémarre", "warn"),
    "created": ("Créé", "neutral"), "dead": ("Hors service", "error"),
}
HEALTH_LABELS = {
    "healthy": ("Sain", "ok"), "unhealthy": ("Défaillant", "error"),
    "starting": ("Vérification", "warn"),
}
UPDATE_LABELS = {
    "up_to_date": ("À jour", "ok"), "update": ("Mise à jour", "warn"),
    "local": ("Image locale", "neutral"), "unknown": ("Inconnu", "neutral"),
}
AUTO_REFRESH_MS = 15_000
_HEALTH_SUFFIX = re.compile(r"\s*\((?:un)?healthy\)|\s*\(health: starting\)")


class EditDialog(QDialog):
    """Modification d'un conteneur : nom, politique de redémarrage, limites."""

    def __init__(self, container: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Modifier {container['name']}")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(14)
        form = QFormLayout()
        form.setSpacing(10)

        self.name_edit = QLineEdit(container["name"])
        form.addRow("Nom", self.name_edit)

        self.restart_combo = QComboBox()
        for label, value in (("Ne pas changer", ""), ("Jamais (no)", "no"),
                             ("Toujours (always)", "always"),
                             ("Sauf arrêt manuel (unless-stopped)", "unless-stopped"),
                             ("En cas d'échec (on-failure)", "on-failure")):
            self.restart_combo.addItem(label, value)
        form.addRow("Redémarrage", self.restart_combo)

        self.mem_spin = QSpinBox()
        self.mem_spin.setRange(0, 65536)
        self.mem_spin.setSuffix(" Mo")
        self.mem_spin.setSpecialValueText("Illimitée")
        form.addRow("Limite mémoire", self.mem_spin)

        self.cpu_spin = QDoubleSpinBox()
        self.cpu_spin.setRange(0.0, 64.0)
        self.cpu_spin.setSingleStep(0.5)
        self.cpu_spin.setSpecialValueText("Illimitée")
        form.addRow("Limite processeur (cœurs)", self.cpu_spin)

        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Appliquer")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("Annuler")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.original_name = container["name"]

    def values(self) -> dict:
        new_name = self.name_edit.text().strip()
        return {
            "new_name": new_name if new_name != self.original_name else "",
            "restart_policy": self.restart_combo.currentData() or "",
            "memory_mb": self.mem_spin.value(),
            "cpus": self.cpu_spin.value(),
        }


class ContainersPage(BasePage):
    title = "Conteneurs"
    subtitle = "Démarrez, surveillez et mettez à jour les conteneurs de Container Station."

    def build_ui(self):
        self.containers: list[dict] = []
        self.updates: dict[str, str] = {}
        self._busy = False
        self._auto = True

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filtrer par nom, image ou état")
        self.filter_edit.setAccessibleName("Filtrer les conteneurs")
        self.filter_edit.addAction(icons.icon("search", style.TEXT_3, 14),
                                   QLineEdit.LeadingPosition)
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setFixedWidth(240)
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.add_action(self.filter_edit)
        self.check_btn = self.action("Vérifier les mises à jour", self._check_updates,
                                     tip="Compare chaque image à son registre")
        more = self.action("Plus  ▾", lambda: None)
        menu = QMenu(more)
        self.auto_action = menu.addAction("Actualisation automatique (15 s)")
        self.auto_action.setCheckable(True)
        self.auto_action.setChecked(True)
        self.auto_action.toggled.connect(self._toggle_auto)
        menu.addAction("Actualiser maintenant", self._force_refresh)
        menu.addSeparator()
        menu.addAction("Nettoyer les images inutilisées…", self._prune)
        more.setMenu(menu)

        # Barre contextuelle : résumé, ou actions sur le conteneur sélectionné
        self.bar = SelectionBar()
        self.count_label, self.selection = self.bar.summary, self.bar.selection
        self.selected_name, self.updated_label = self.bar.name, self.bar.right
        self.start_btn = self.bar.add_button("Démarrer", self._primary_state_action)
        self.restart_btn = self.bar.add_button(
            "Redémarrer", lambda: self._on_selected(self._action, "restart"))
        self.logs_btn = self.bar.add_button("Journaux", lambda: self._on_selected(self._logs))
        self.update_btn = self.bar.add_button("Mettre à jour…",
                                              lambda: self._on_selected(self._update))
        self.more_btn = self.bar.add_button("Plus  ▾", self._show_more_menu)
        self.layout_root.addWidget(self.bar)

        self.table = QTableWidget()
        setup_table(self.table, ["Nom", "État", "Santé", "Image", "Ports", "Image à jour",
                                 "Statut"], status_cols=(1, 2, 5))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.cellDoubleClicked.connect(lambda *_: self._on_selected(self._logs))
        self.layout_root.addWidget(self.table)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    # ---- Rafraîchissement (manuel + auto) ----
    def on_show(self):
        super().on_show()
        if self._auto:
            self.timer.start(AUTO_REFRESH_MS)

    def on_hide(self):
        self.timer.stop()

    def on_disconnected(self):
        self.timer.stop()
        super().on_disconnected()

    def _toggle_auto(self, enabled):
        self._auto = enabled
        if enabled and self.isVisible() and self.app.is_connected:
            self.timer.start(AUTO_REFRESH_MS)
            self._tick()
        else:
            self.timer.stop()

    def _tick(self):
        if not self._busy:
            self.refresh()

    def _force_refresh(self):
        self._busy = False
        self.refresh()

    def refresh(self):
        if not self.app.is_connected or self._busy:
            return
        self._busy = True
        if not self.containers:
            self.count_label.setText("Chargement des conteneurs…")
        run_async(lambda ssh=self.ssh: docker.list_containers(ssh),
                  on_done=self._fill,
                  on_error=self._on_refresh_error, label="liste des conteneurs")

    def _on_refresh_error(self, message: str):
        self._busy = False
        self.count_label.setText("")
        show_error(self, message, "Docker indisponible")

    def _check_updates(self):
        if not self.ensure_connected() or self._busy:
            return
        self._busy = True
        self.check_btn.setEnabled(False)
        self.check_btn.setText("Vérification…")

        def scan(ssh=self.ssh):
            containers = self.containers or docker.list_containers(ssh)
            images = [c["image"] for c in containers]
            digests = docker.get_image_digests(ssh, images)
            # Registres interrogés en parallèle, une seule fois par image (audit PERF-03)
            checked = registry.check_many(
                (c["name"], c["image"], digests.get(c["image"], "")) for c in containers)
            results = {name: res["status"] for name, res in checked.items()}
            return containers, results

        run_async(scan, on_done=self._on_updates, on_error=self._on_scan_error,
                  label="Vérification des mises à jour d'images", track=True)

    def _reset_check_btn(self):
        self.check_btn.setEnabled(True)
        self.check_btn.setText("Vérifier les mises à jour")

    def _on_updates(self, payload):
        containers, results = payload
        self.updates = results
        self._reset_check_btn()
        self._fill(containers)  # remet _busy à False
        n = sum(1 for s in results.values() if s == "update")
        show_info(self, f"{n} image{'s' if n > 1 else ''} à mettre à jour sur "
                        f"{len(results)} conteneur(s)." if n else
                  "Toutes les images vérifiables sont à jour.", "Mises à jour des images")

    def _on_scan_error(self, message: str):
        self._busy = False
        self._reset_check_btn()
        show_error(self, message, "Vérification des mises à jour")

    def _fill(self, containers: list[dict]):
        self._busy = False
        # La sélection est un numéro de ligne : sans clearSelection, après une recréation
        # (nouvel identifiant) ou un ajout/retrait, elle désignait un AUTRE conteneur
        # (constaté : « wallos » après la mise à jour de qtb-test). On resélectionne par
        # nom, stable quand un conteneur est recréé.
        selected = (self._selected() or {}).get("name")
        self.table.clearSelection()
        self.containers = containers
        self.table.setRowCount(len(containers))
        for row, c in enumerate(containers):
            name = QTableWidgetItem(c["name"])
            name.setData(Qt.UserRole, c["id"])
            self.table.setItem(row, 0, name)
            state = c["state"]
            self.table.setItem(row, 1, status_item(*STATE_LABELS.get(state, (state, "neutral"))))
            self.table.setItem(row, 2, status_item(*HEALTH_LABELS.get(c.get("health", ""),
                                                                      ("", "neutral"))))
            self.table.setItem(row, 3, mono_item(c["image"]))
            self.table.setItem(row, 4, mono_item(c["ports"]))
            upd = self.updates.get(c["name"], "")
            self.table.setItem(row, 5, status_item(*UPDATE_LABELS.get(upd, ("", "neutral"))))
            # La santé a sa colonne : « Up 3 days (healthy) » → « Up 3 days »
            status = QTableWidgetItem(_HEALTH_SUFFIX.sub("", c["status"]))
            status.setForeground(QColor(style.TEXT_2))
            self.table.setItem(row, 6, status)
            if c["name"] == selected:
                self.table.selectRow(row)
        # Les lignes gardent les drapeaux « masqué » du filtre précédent (par numéro) et Qt
        # ignore les lignes masquées : la colonne État était ajustée sur un autre conteneur
        # (« Redémarre » rogné). On ajuste sur toutes les lignes, puis on refiltre.
        for row in range(len(containers)):
            self.table.setRowHidden(row, False)
        fit_columns(self.table, 300)
        self._apply_filter()
        running = sum(1 for c in containers if c["state"] == "running")
        unhealthy = sum(1 for c in containers if c.get("health") == "unhealthy")
        parts = [f"{running} actif{'s' if running > 1 else ''} sur {len(containers)}"]
        if unhealthy:
            parts.append(f"{unhealthy} défaillant{'s' if unhealthy > 1 else ''}")
        n_updates = sum(1 for s in self.updates.values() if s == "update")
        if n_updates:
            parts.append(f"{n_updates} mise{'s' if n_updates > 1 else ''} à jour disponible"
                         + ("s" if n_updates > 1 else ""))
        self.count_label.setText(" · ".join(parts))
        style.set_tone(self.count_label, "error" if unhealthy else "")
        self.updated_label.setText(f"Actualisé à {time.strftime('%H:%M:%S')}")
        self._on_selection()

    def _apply_filter(self, *_):
        words = self.filter_edit.text().lower().split()
        for row, c in enumerate(self.containers):
            hay = (f"{c['name']} {c['image']} {c['state']} {c.get('health', '')} "
                   f"{STATE_LABELS.get(c['state'], ('',))[0]}").lower()
            self.table.setRowHidden(row, not all(w in hay for w in words))
        # Une ligne masquée par le filtre ne doit pas rester la cible des actions.
        rows = self.table.selectionModel().selectedRows()
        if rows and self.table.isRowHidden(rows[0].row()):
            self.table.clearSelection()

    def _selected(self) -> dict | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        row = rows[0].row()
        return self.containers[row] if 0 <= row < len(self.containers) else None

    def _on_selected(self, fn, *args):
        c = self._selected()
        if c is not None:
            fn(c, *args)

    def _on_selection(self):
        c = self._selected()
        self.bar.set_selected(c["name"] if c else None)
        if c is None:
            return
        running = c["state"] == "running"
        paused = c["state"] == "paused"
        self.start_btn.setText("Arrêter" if running else "Reprendre" if paused else "Démarrer")
        self.restart_btn.setEnabled(running)

    def _primary_state_action(self):
        c = self._selected()
        if c is None:
            return
        action = {"running": "stop", "paused": "unpause"}.get(c["state"], "start")
        self._action(c, action)

    def _more_menu(self, c: dict) -> QMenu:
        menu = QMenu(self)
        if c["state"] == "running":
            menu.addAction("Mettre en pause", lambda: self._action(c, "pause"))
        menu.addAction("Inspecter la configuration", lambda: self._inspect(c))
        menu.addAction("Modifier…", lambda: self._edit(c))
        menu.addSeparator()
        menu.addAction("Supprimer…", lambda: self._remove(c))
        return menu

    def _show_more_menu(self):
        c = self._selected()
        if c is not None:
            self._more_menu(c).exec(self.more_btn.mapToGlobal(self.more_btn.rect().bottomLeft()))

    def _context_menu(self, pos):
        c = self._selected()
        if c is None:
            return
        menu = QMenu(self)
        if c["state"] == "running":
            menu.addAction("Arrêter", lambda: self._action(c, "stop"))
            menu.addAction("Redémarrer", lambda: self._action(c, "restart"))
            menu.addAction("Mettre en pause", lambda: self._action(c, "pause"))
        elif c["state"] == "paused":
            menu.addAction("Reprendre", lambda: self._action(c, "unpause"))
        else:
            menu.addAction("Démarrer", lambda: self._action(c, "start"))
        menu.addSeparator()
        menu.addAction("Journaux", lambda: self._logs(c))
        menu.addAction("Inspecter la configuration", lambda: self._inspect(c))
        menu.addSeparator()
        menu.addAction("Mettre à jour…", lambda: self._update(c))
        menu.addAction("Modifier…", lambda: self._edit(c))
        menu.addAction("Supprimer…", lambda: self._remove(c))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    # ---- Actions ----
    def _after_action(self):
        """Force une actualisation immédiate (même si une auto-actualisation traîne)."""
        self._busy = False
        self.refresh()

    def _action(self, c: dict, action: str):
        labels = {"start": "Démarrage", "stop": "Arrêt", "restart": "Redémarrage",
                  "pause": "Mise en pause", "unpause": "Reprise", "kill": "Arrêt forcé"}
        run_async(lambda ssh=self.ssh: docker.container_action(ssh, c["id"], action),
                  on_done=lambda _: self._after_action(),
                  on_error=lambda e: show_error(self, e, f"{labels[action]} impossible"),
                  label=f"{labels[action]} de {c['name']}", track=True)

    def _logs(self, c: dict):
        run_async(lambda ssh=self.ssh: docker.container_logs(ssh, c["id"]),
                  on_done=lambda text: TextDialog(
                      f"Journaux de {c['name']} (300 dernières lignes)",
                      text or "(aucune sortie)", self, end=True).exec(),
                  on_error=lambda e: show_error(self, e), label=f"journaux de {c['name']}")

    def _inspect(self, c: dict):
        run_async(lambda ssh=self.ssh: docker.inspect_container(ssh, c["id"]),
                  on_done=lambda data: TextDialog(
                      f"Configuration de {c['name']}",
                      json.dumps(data, indent=2, ensure_ascii=False), self).exec(),
                  on_error=lambda e: show_error(self, e), label=f"inspection de {c['name']}")

    def _update(self, c: dict):
        text = (f"Mettre à jour « {c['name']} » ?\n\n"
                f"1. Téléchargement de la dernière version de {c['image']}\n"
                "2. Recréation du conteneur avec sa configuration actuelle\n"
                "   (par docker compose si le conteneur en provient, sinon par l'API Docker)\n\n"
                "L'ancien conteneur est conservé jusqu'à la réussite de "
                "l'opération, puis supprimé.")
        if docker.api_known_available(self.ssh) is False:        # audit REL-22
            text += ("\n\nL'API Docker est indisponible sur ce NAS : la recréation se fera "
                     "par une commande docker run reconstruite, qui ne conserve ni "
                     "l'entrypoint, ni l'utilisateur, ni les limites, ni le healthcheck.")
        if not confirm(self, "Mettre à jour le conteneur", text, action="Mettre à jour"):
            return

        def after(ok):
            if ok:
                self.updates.pop(c["name"], None)
            self._after_action()

        run_operation(self, f"Mise à jour de {c['name']}",
                      lambda on_line, _p, ssh=self.ssh:
                      docker.update_container(ssh, c["id"], on_line), after=after)

    def _edit(self, c: dict):
        dlg = EditDialog(c, self)
        try:                                    # lu après exec() : pas de WA_DeleteOnClose
            if dlg.exec() != QDialog.Accepted:
                return
            values = dlg.values()
        finally:
            dlg.deleteLater()
        if not any(values.values()):
            return
        run_async(lambda ssh=self.ssh: docker.update_container_settings(
                      ssh, c["id"], **values),
                  on_done=lambda _: (show_info(self, f"{c['name']} modifié."),
                                     self._after_action()),
                  on_error=lambda e: show_error(self, e), label=f"modification de {c['name']}",
                  track=True)

    def _remove(self, c: dict):
        if not confirm(self, "Supprimer le conteneur",
                       f"Supprimer définitivement le conteneur « {c['name']} » ?\n\n"
                       "Ses volumes et ses données ne sont pas supprimés.",
                       action="Supprimer", danger=True):
            return
        run_async(lambda ssh=self.ssh: docker.remove_container(ssh, c["id"]),
                  on_done=lambda _: self._after_action(),
                  on_error=lambda e: show_error(self, e), label=f"suppression de {c['name']}",
                  track=True)

    def _prune(self):
        if not self.ensure_connected():
            return
        if not confirm(self, "Nettoyer les images",
                       "Supprimer les images Docker qui ne sont plus utilisées par aucun "
                       "conteneur (images « dangling ») ?", action="Nettoyer"):
            return
        run_operation(self, "Nettoyage des images",
                      lambda on_line, _p, ssh=self.ssh: docker.prune_images(ssh, on_line))

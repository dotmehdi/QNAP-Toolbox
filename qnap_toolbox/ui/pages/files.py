"""Explorateur de fichiers à deux panneaux (PC ↔ NAS, NAS ↔ NAS, PC ↔ PC).

Clavier (façon Total Commander) : F3 ouvrir, F4 modifier, F5 copier vers l'autre
panneau, F6 déplacer, F7 nouveau dossier, F8 / Suppr supprimer (Maj : l'inverse du
réglage), F2 renommer, Alt+Entrée propriétés, Retour arrière dossier parent, Ctrl+R
actualiser, Ctrl+H fichiers cachés, Ctrl+F rechercher, Ctrl+L chemin, Ctrl+Maj+L lien
symbolique, Ctrl+M renommer en lot, Maj+F2 comparer les panneaux, Alt+F5 compresser,
Alt+F9 extraire, Espace taille d'un dossier, + / - / * sélectionner, désélectionner,
inverser. Glisser-déposer entre panneaux (Maj : déplacer) et depuis l'Explorateur Windows.
Sur le NAS : corbeille réseau du partage et restauration à l'emplacement d'origine.
"""

import fnmatch
import json
import os
import posixpath
import tempfile
import threading

from PySide6.QtCore import (
    QEvent,
    QFileSystemWatcher,
    QItemSelectionModel,
    QMimeData,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMenu,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...qnap import files, shares
from ...workers import run_async
from .. import icons, style
from ..file_dialogs import (
    BatchRenameDialog,
    ChecksumDialog,
    ExplorerSettingsDialog,
    PropertiesDialog,
    SearchDialog,
    SymlinkDialog,
    ask_compress,
    ask_conflict,
    ask_delete_mode,
    explorer_settings,
    fmt_date,
    fmt_size,
)
from ..widgets import (
    StatusDot,
    confirm,
    dim_label,
    notify,
    run_operation,
    setup_table,
    show_error,
)
from . import BasePage

MIME = "application/x-qnap-toolbox-files"
PATH_ROLE = Qt.UserRole + 40
SORT_ROLE = Qt.UserRole + 41
COLUMNS = ["Nom", "Taille", "Modifié", "Droits", "Propriétaire"]

NONE, SHIFT, CTRL, ALT = 0, 1, 2, 4
KEYS = {
    (Qt.Key_F2, NONE): "rename", (Qt.Key_F3, NONE): "view", (Qt.Key_F4, NONE): "edit",
    (Qt.Key_Return, NONE): "open", (Qt.Key_Enter, NONE): "open",
    (Qt.Key_F5, NONE): "copy", (Qt.Key_F6, NONE): "move", (Qt.Key_F7, NONE): "mkdir",
    (Qt.Key_F8, NONE): "delete", (Qt.Key_Delete, NONE): "delete",
    (Qt.Key_F8, SHIFT): "delete_inverse", (Qt.Key_Delete, SHIFT): "delete_inverse",
    (Qt.Key_Backspace, NONE): "up", (Qt.Key_Return, ALT): "properties",
    (Qt.Key_Enter, ALT): "properties", (Qt.Key_R, CTRL): "refresh",
    (Qt.Key_H, CTRL): "hidden", (Qt.Key_F, CTRL): "search", (Qt.Key_L, CTRL): "path",
    (Qt.Key_L, CTRL | SHIFT): "symlink",
    (Qt.Key_M, CTRL): "multirename", (Qt.Key_F2, SHIFT): "compare",
    (Qt.Key_F5, ALT): "compress", (Qt.Key_F9, ALT): "extract", (Qt.Key_Space, NONE): "dir_size",
    (Qt.Key_Plus, NONE): "select", (Qt.Key_Minus, NONE): "unselect",
    (Qt.Key_Asterisk, NONE): "invert",
}


def _mods(event) -> int:
    m = event.modifiers()
    return ((SHIFT if m & Qt.ShiftModifier else 0) | (CTRL if m & Qt.ControlModifier else 0)
            | (ALT if m & Qt.AltModifier else 0))


class SortItem(QTableWidgetItem):
    """Tri par clé (dossiers d'abord, tailles numériques, dates)."""

    def __lt__(self, other):
        a, b = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if a is None or b is None:
            return super().__lt__(other)
        return a < b


class FileTable(QTableWidget):
    """Liste d'un panneau : raccourcis clavier et glisser-déposer."""

    command = Signal(str)
    dropped = Signal(list, object, bool)        # chemins, panneau source (ou None), déplacer

    def __init__(self, pane):
        super().__init__()
        self.pane = pane
        setup_table(self, COLUMNS)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        self.setSortingEnabled(True)
        self.verticalHeader().setDefaultSectionSize(30)
        self.setTextElideMode(Qt.ElideRight)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def _lookup(self, event) -> str:
        return KEYS.get((event.key(), _mods(event)), "")

    def event(self, e):
        # Les touches de l'explorateur priment sur les raccourcis de la fenêtre (F5).
        if e.type() == QEvent.ShortcutOverride and self._lookup(e):
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        cmd = self._lookup(e)
        if cmd:
            self.command.emit(cmd)
            return
        super().keyPressEvent(e)

    # ---- Glisser-déposer ----
    def mimeTypes(self):
        return [MIME, "text/uri-list"]

    def mimeData(self, items):
        data = QMimeData()
        paths = self.pane.selected_paths()
        data.setData(MIME, json.dumps({"pane": id(self.pane), "paths": paths}).encode())
        if self.pane.fs is not None and self.pane.fs.kind == "local":
            data.setUrls([QUrl.fromLocalFile(p) for p in paths])     # vers l'Explorateur
        return data

    def _accepts(self, event) -> bool:
        md = event.mimeData()
        if md.hasFormat(MIME):
            return json.loads(bytes(md.data(MIME)).decode())["pane"] != id(self.pane)
        return md.hasUrls() and all(u.isLocalFile() for u in md.urls())

    def dragEnterEvent(self, event):
        if self._accepts(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._accepts(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if not self._accepts(event):
            event.ignore()
            return
        md = event.mimeData()
        move = bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
        if md.hasFormat(MIME):
            payload = json.loads(bytes(md.data(MIME)).decode())
            self.dropped.emit(payload["paths"], payload["pane"], move)
        else:
            self.dropped.emit([u.toLocalFile() for u in md.urls()], None, move)
        event.setDropAction(Qt.CopyAction)
        event.accept()


class FilePane(QWidget):
    """Un panneau : source (PC ou NAS), chemin, filtre, liste, résumé."""

    activated = Signal(object)

    def __init__(self, page, side: str):
        super().__init__()
        self.page, self.side = page, side
        self.fs = None
        self.path = ""
        self.back: list[str] = []
        self.entries: list[files.Entry] = []
        self.dir_sizes: dict[str, int] = {}        # tailles de dossiers calculées (Espace)
        self._select_after: str | None = None
        self._generation = 0
        self._target: str | None = None        # navigation en cours

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.dot = StatusDot(8, "neutral")
        self.dot.setToolTip("Panneau actif")
        top.addWidget(self.dot)
        self.source = QComboBox()
        self.source.addItem("Ce PC", "local")
        self.source.addItem("NAS", "nas")
        self.source.setAccessibleName(f"Source du panneau {side}")
        self.source.activated.connect(lambda _i: self.page.switch_source(self,
                                                                         self.source.currentData()))
        top.addWidget(self.source)
        self.path_edit = QLineEdit()
        self.path_edit.setFont(style.mono_font(9.5))
        self.path_edit.setAccessibleName(f"Chemin du panneau {side}")
        self.path_edit.returnPressed.connect(self._typed_path)
        top.addWidget(self.path_edit, 1)
        for icon_name, tip, slot in (("back", "Précédent", self.go_back),
                                     ("up", "Dossier parent (Retour arrière)",
                                      self.go_up),
                                     ("folder", "Favoris et dossiers partagés", self._favorites),
                                     ("refresh", "Actualiser (Ctrl+R)", self.reload)):
            btn = QPushButton()
            btn.setObjectName("ghost")
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            icons.set_icon(btn, icon_name, 14)
            btn.clicked.connect(slot)
            top.addWidget(btn)
            if icon_name == "folder":
                self.fav_btn = btn
        layout.addLayout(top)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrer ce dossier")
        self.filter.setClearButtonEnabled(True)
        self.filter.setAccessibleName(f"Filtrer le panneau {side}")
        self.filter.textChanged.connect(lambda _t: self._populate())
        layout.addWidget(self.filter)

        self.table = FileTable(self)
        self.table.command.connect(lambda cmd: self.page.run_command(self, cmd))
        self.table.dropped.connect(lambda paths, src, move: self.page.dropped(self, paths, src,
                                                                              move))
        self.table.cellDoubleClicked.connect(lambda *_: self.page.run_command(self, "open"))
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.itemSelectionChanged.connect(self._summarize)
        layout.addWidget(self.table, 1)
        self.summary = dim_label("", wrap=False)
        layout.addWidget(self.summary)
        for w in (self.table, self.path_edit, self.filter, self.source):
            w.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.FocusIn:
            self.activated.emit(self)
        return False

    def _typed_path(self):
        text = self.path_edit.text().strip()
        self.navigate("" if text == "Ce PC" and self.fs.kind == "local" else text)

    def set_active(self, active: bool):
        self.dot.set_tone("accent" if active else "neutral")

    # ---- Navigation ----
    def set_fs(self, fs, path: str):
        self.fs = fs
        self.source.setCurrentIndex(self.source.findData(fs.kind))
        self.back.clear()
        self.navigate(path, record=False)

    def navigate(self, path: str, record: bool = True, select: str | None = None):
        if self.fs is None:
            return
        self._generation += 1
        generation = self._generation
        self._target = path
        self.summary.setText("Lecture…")

        def done(entries):
            if generation != self._generation:
                return
            self._target = None
            if record and self.path and self.path != path:
                self.back.append(self.path)
            if path != self.path:
                self.dir_sizes = {}
            self.path, self.entries = path, entries
            self.path_edit.setText(path or "Ce PC")
            self._select_after = select
            self._populate()

        def failed(message):
            if generation == self._generation:
                self._target = None
                self.path_edit.setText(self.path)
                self._summarize()
                show_error(self, message)

        run_async(self.fs.listdir, done, failed, path, label="Lecture du dossier")

    def reload(self, select: str | None = None):
        """Relit le dossier ; une navigation encore en cours n'est pas annulée (une
        actualisation arrivée en retard ne ramène pas dans l'ancien dossier)."""
        if self.fs is None:
            return
        if self._target is not None:
            self.navigate(self._target, record=False, select=select)
            return
        keep = select or (self.current_entry().name if self.current_entry() else None)
        self.navigate(self.path, record=False, select=keep)

    def go_up(self):
        if self.fs is not None and self.path:
            name = self.fs.split(self.path.rstrip("/\\"))[1] or self.path
            self.navigate(self.fs.parent(self.path), select=name)

    def go_back(self):
        if self.back:
            self.navigate(self.back.pop(), record=False)

    def _populate(self):
        if self.fs is None:
            return
        s = self.page.settings
        needle = self.filter.text().strip().lower()
        shown = [e for e in self.entries
                 if (s["show_hidden"] or not e.hidden or (e.system and s["show_system"]))
                 and (s["show_system"] or not e.system)
                 and (not needle or needle in e.name.lower())]
        table = self.table
        table.setSortingEnabled(False)
        table.setRowCount(len(shown))
        folder_icon = icons.icon("folder", style.ACCENT, 16)
        file_icon = icons.icon("document", style.TEXT_3, 16)
        link_icon = icons.icon("external", style.TEXT_3, 16)
        first = 1 if s["folders_first"] else 0          # groupe de tri des fichiers
        for row, e in enumerate(shown):
            group = 0 if e.is_dir else first
            name = SortItem(e.name + (f"  → {e.link}" if e.is_link else ""))
            name.setIcon(link_icon if e.is_link else folder_icon if e.is_dir else file_icon)
            name.setData(PATH_ROLE, e.path)
            name.setData(SORT_ROLE, (group, e.name.lower()))
            name.setToolTip(e.path + (f"\nLien vers {e.link}" if e.is_link else ""))
            known = self.dir_sizes.get(e.path)
            size = SortItem(fmt_size(known, s["exact_sizes"]) if known is not None
                            else "" if e.is_dir else fmt_size(e.size, s["exact_sizes"]))
            size.setData(SORT_ROLE, (group, known if known is not None else e.size))
            size.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            date = SortItem(fmt_date(e.mtime))
            date.setData(SORT_ROLE, (group, e.mtime))
            perms = SortItem(e.perms)
            perms.setFont(style.mono_font(9))
            owner = SortItem(f"{e.owner}:{e.group}" if e.owner else "")
            for col, item in enumerate((name, size, date, perms, owner)):
                table.setItem(row, col, item)
        table.setSortingEnabled(True)
        table.setColumnHidden(3, not s["show_perms"] or self.fs.kind == "local")
        table.setColumnHidden(4, not s["show_owner"] or self.fs.kind == "local")
        table.resizeColumnToContents(1)
        table.resizeColumnToContents(2)
        if table.columnWidth(0) < 260:
            table.setColumnWidth(0, 260)
        target = self._select_after
        self._select_after = None
        row = next((r for r in range(table.rowCount())
                    if target and self.fs.split(table.item(r, 0).data(PATH_ROLE)
                                                .rstrip("/\\"))[1] == target),
                   0 if table.rowCount() else -1)
        if row >= 0:
            table.setCurrentCell(row, 0)
        self._summarize()

    def _summarize(self):
        sel = self.selected_entries()
        hidden = len(self.entries) - self.table.rowCount()
        text = f"{self.table.rowCount()} élément(s)"
        if hidden:
            text += f" ({hidden} masqué(s))"
        if sel:
            total = sum(self.dir_sizes.get(e.path, 0) if e.is_dir else e.size for e in sel)
            text += f" — {len(sel)} sélectionné(s), {fmt_size(total, False)}"
        if self.fs is not None and self.fs.kind == "nas" and self.path:
            found = files.share_of(self.path, self.fs.shares)
            if found:
                text += f" — partage {found[0]}"
        self.summary.setText(text)

    # ---- Sélection ----
    def selected_entries(self) -> list[files.Entry]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        by_path = {e.path: e for e in self.entries}
        out = []
        for r in rows:
            item = self.table.item(r, 0)
            if item and item.data(PATH_ROLE) in by_path:
                out.append(by_path[item.data(PATH_ROLE)])
        return out

    def selected_paths(self) -> list[str]:
        return [e.path for e in self.selected_entries()]

    def current_entry(self) -> files.Entry | None:
        item = self.table.item(self.table.currentRow(), 0) if self.table.currentRow() >= 0 \
            else None
        if item is None:
            return None
        return next((e for e in self.entries if e.path == item.data(PATH_ROLE)), None)

    # ---- Menus ----
    def _context_menu(self, pos):
        self.activated.emit(self)
        menu = QMenu(self)
        entry = self.current_entry()
        nas = self.fs is not None and self.fs.kind == "nas"
        if entry is not None:
            menu.addAction("Ouvrir\tEntrée", lambda: self.page.run_command(self, "open"))
            if not entry.is_dir and nas:
                menu.addAction("Modifier et renvoyer\tF4",
                               lambda: self.page.run_command(self, "edit"))
            menu.addSeparator()
            menu.addAction("Copier vers l'autre panneau\tF5",
                           lambda: self.page.run_command(self, "copy"))
            menu.addAction("Déplacer vers l'autre panneau\tF6",
                           lambda: self.page.run_command(self, "move"))
            menu.addAction("Renommer\tF2", lambda: self.page.run_command(self, "rename"))
            menu.addAction("Supprimer\tSuppr", lambda: self.page.run_command(self, "delete"))
            menu.addAction("Supprimer (inverse du réglage)\tMaj+Suppr",
                           lambda: self.page.run_command(self, "delete_inverse"))
            menu.addSeparator()
            menu.addAction("Copier le chemin",
                           lambda: QApplication.clipboard().setText(
                               "\n".join(self.selected_paths())))
        menu.addAction("Nouveau dossier\tF7", lambda: self.page.run_command(self, "mkdir"))
        if nas:
            menu.addAction("Créer un lien symbolique…\tCtrl+Maj+L",
                           lambda: self.page.run_command(self, "symlink"))
        self._tools_menu(menu, entry, nas)
        if entry is not None:
            menu.addSeparator()
            menu.addAction("Propriétés\tAlt+Entrée",
                           lambda: self.page.run_command(self, "properties"))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _tools_menu(self, menu, entry, nas):
        run = self.page.run_command
        sel = self.selected_entries()
        tools = menu.addMenu("Outils")
        if sel:
            tools.addAction("Renommer en lot…\tCtrl+M", lambda: run(self, "multirename"))
            tools.addAction("Compresser…\tAlt+F5", lambda: run(self, "compress"))
            if any(not e.is_dir for e in sel):
                tools.addAction("Empreinte SHA-256…", lambda: run(self, "checksum"))
            if any(e.is_dir for e in sel):
                tools.addAction("Calculer la taille\tEspace", lambda: run(self, "dir_size"))
        if entry is not None and not entry.is_dir and files.archive_kind(entry.name):
            tools.addAction("Extraire ici\tAlt+F9", lambda: run(self, "extract"))
        tools.addSeparator()
        tools.addAction("Sélectionner…\t+", lambda: run(self, "select"))
        tools.addAction("Désélectionner…\t-", lambda: run(self, "unselect"))
        tools.addAction("Inverser la sélection\t*", lambda: run(self, "invert"))
        tools.addAction("Comparer les deux panneaux\tMaj+F2", lambda: run(self, "compare"))
        if nas and self.path and files.share_of(self.path, self.fs.shares):
            menu.addSeparator()
            if any(files.original_path(e.path, self.fs.shares) for e in sel):
                menu.addAction("Restaurer à l'emplacement d'origine",
                               lambda: run(self, "restore"))
            menu.addAction("Ouvrir la corbeille du partage", lambda: run(self, "recycle"))

    def select_names(self, names: set, mode=QItemSelectionModel.Select):
        """Sélectionne (ou désélectionne, inverse) les lignes dont le nom est dans `names`."""
        model = self.table.selectionModel()
        for r in range(self.table.rowCount()):
            path = self.table.item(r, 0).data(PATH_ROLE).rstrip("/\\")
            if self.fs.split(path)[1] in names:
                model.select(self.table.model().index(r, 0), mode | QItemSelectionModel.Rows)
        self._summarize()

    def _favorites(self):
        if self.fs is None:
            return
        menu = QMenu(self)
        kind = self.fs.kind
        if kind == "nas":
            state = self.page.share_state
            sub = menu.addMenu("Dossiers partagés")
            for share in sorted(state.shares if state else [], key=lambda s: s.name.lower()):
                if share.path:
                    sub.addAction(share.name, lambda p=share.path: self.navigate(p))
            menu.addAction("Tous les volumes (/share)", lambda: self.navigate("/share"))
            user = getattr(self.page.ssh, "username", "")
            if user:
                menu.addAction("Mon dossier personnel",
                               lambda: self.navigate(f"/share/homes/{user}"))
            menu.addAction("Racine du système (/)", lambda: self.navigate("/"))
        else:
            menu.addAction("Lecteurs", lambda: self.navigate(""))
            home = self.fs.home()
            for label, path in (("Dossier personnel", home),
                                ("Bureau", os.path.join(home, "Desktop")),
                                ("Téléchargements", os.path.join(home, "Downloads")),
                                ("Documents", os.path.join(home, "Documents"))):
                if os.path.isdir(path):
                    menu.addAction(label, lambda p=path: self.navigate(p))
        marks = self.page.settings["bookmarks"].get(kind, [])
        if marks:
            menu.addSeparator()
            for mark in marks:
                menu.addAction(mark, lambda p=mark: self.navigate(p))
        menu.addSeparator()
        if self.path and self.path not in marks:
            menu.addAction("Ajouter ce dossier aux favoris",
                           lambda: self.page.bookmark(kind, self.path, True))
        if self.path in marks:
            menu.addAction("Retirer ce dossier des favoris",
                           lambda: self.page.bookmark(kind, self.path, False))
        menu.exec(self.fav_btn.mapToGlobal(self.fav_btn.rect().bottomLeft()))


class FilesPage(BasePage):
    title = "Explorateur"
    subtitle = ("Deux panneaux, PC et NAS : F5 copier, F6 déplacer, Suppr corbeille "
                "réseau, F4 modifier un fichier du NAS, Alt+Entrée droits et accès.")

    def build_ui(self):
        self.local = files.LocalFS()
        self.remote: files.RemoteFS | None = None
        self.share_state: shares.ShareState | None = None
        self._initialized = False
        self._edits: dict[str, str] = {}           # copie locale → chemin sur le NAS
        self._edit_timers: dict[str, QTimer] = {}
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._edited)

        self.admin_btn = self.action("Mode administrateur", self._toggle_admin,
                                     tip="Opérations sur le NAS par sudo (fichiers protégés, "
                                         "propriétaires)")
        self.admin_btn.setCheckable(True)
        self.action("Rechercher", lambda: self.run_command(self.active, "search"),
                    tip="Recherche par nom dans le dossier courant (Ctrl+F)")
        self.action("Lien symbolique…", lambda: self.run_command(self.active, "symlink"),
                    tip="Créer un lien symbolique sur le NAS (Ctrl+Maj+L)")
        self.icon_action("settings", "Réglages de l'explorateur", self._open_settings)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        self.left, self.right = FilePane(self, "gauche"), FilePane(self, "droit")
        for pane in (self.left, self.right):
            pane.activated.connect(self._activate)
            split.addWidget(pane)
        self.layout_root.addWidget(split, 1)
        self.active = self.left
        self.left.set_active(True)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        for text, cmd in (("F3 Ouvrir", "view"), ("F4 Modifier", "edit"),
                          ("F5 Copier", "copy"), ("F6 Déplacer", "move"),
                          ("F7 Nouveau dossier", "mkdir"), ("F8 Supprimer", "delete"),
                          ("F2 Renommer", "rename"), ("Propriétés", "properties")):
            btn = QPushButton(text)
            btn.setFocusPolicy(Qt.NoFocus)          # le panneau actif garde le focus
            btn.clicked.connect(lambda _=False, c=cmd: self.run_command(self.active, c))
            bar.addWidget(btn)
        bar.addStretch()
        self.layout_root.addLayout(bar)

    @property
    def settings(self) -> dict:
        return explorer_settings(self.app.config)

    def _save_settings(self, values: dict):
        self.app.config.set("explorer", values)
        self.app.config.save()

    # ---- Cycle de vie ----
    def refresh(self):
        s = self.settings
        if self.remote is None:
            self.remote = files.RemoteFS(self.ssh, admin=s["admin_default"])
            self.admin_btn.setChecked(self.remote.admin)
        run_async(shares.load_state, self._got_state, lambda _m: None,
                  self.ssh, label="Lecture des dossiers partagés")
        if not self._initialized:
            self._initialized = True
            remembered = s["paths"] if s["remember_paths"] else {}
            for pane, key in ((self.left, "left"), (self.right, "right")):
                kind, path = remembered.get(key, (s[key], None))
                fs = self.remote if kind == "nas" else self.local
                pane.set_fs(fs, path if path is not None else self._home(kind))
        else:
            for pane in (self.left, self.right):
                if pane.fs is not None and pane.fs.kind == "nas":
                    pane.fs = self.remote
                pane.reload()
        self.active.table.setFocus()

    def _got_state(self, state):
        self.share_state = state
        if self.remote is not None:
            self.remote.shares = shares.share_map(state.shares, state.recycle_enabled)
        for pane in (self.left, self.right):
            pane._summarize()

    def _home(self, kind: str) -> str:
        s = self.settings
        if kind == "nas":
            return s["nas_home"] or "/share"
        return s["local_home"] if s["local_home"] and os.path.isdir(s["local_home"]) \
            else self.local.home()

    def on_hide(self):
        if self._initialized and self.settings["remember_paths"]:
            values = self.settings
            values["paths"] = {key: [p.fs.kind, p.path] for key, p in
                               (("left", self.left), ("right", self.right)) if p.fs is not None}
            self._save_settings(values)

    def on_connected(self):
        if self.remote is not None:
            self.remote.reset()
            self.remote.ssh = self.ssh
        super().on_connected()

    def on_disconnected(self):
        if self.remote is not None:
            self.remote.reset()
        super().on_disconnected()

    # ---- Panneaux ----
    def _activate(self, pane):
        self.active = pane
        self.left.set_active(pane is self.left)
        self.right.set_active(pane is self.right)

    def other(self, pane) -> FilePane:
        return self.right if pane is self.left else self.left

    def switch_source(self, pane, kind: str):
        if pane.fs is not None and pane.fs.kind == kind:
            return
        pane.set_fs(self.remote if kind == "nas" else self.local, self._home(kind))

    def bookmark(self, kind: str, path: str, add: bool):
        values = self.settings
        marks = dict(values["bookmarks"])
        current = [m for m in marks.get(kind, []) if m != path]
        marks[kind] = current + [path] if add else current
        values["bookmarks"] = marks
        self._save_settings(values)

    def _toggle_admin(self, checked: bool):
        if self.remote is None:
            return
        if checked and not confirm(
                self, "Mode administrateur",
                "Les opérations sur le NAS passeront par sudo, avec tous les droits : un "
                "fichier système supprimé ou modifié par erreur peut empêcher le NAS de "
                "fonctionner. Les volumes et dossiers partagés restent protégés.",
                "Activer", danger=True):
            self.admin_btn.setChecked(False)
            return
        self.remote.admin = checked
        notify("Mode administrateur " + ("activé." if checked else "désactivé."),
               "Explorateur", "warn" if checked else "info")

    def _open_settings(self):
        dialog = ExplorerSettingsDialog(self.settings, self)
        try:
            if dialog.exec() != ExplorerSettingsDialog.Accepted:
                return
            values = dialog.values()
        finally:
            dialog.deleteLater()
        self._save_settings(values)
        for pane in (self.left, self.right):
            pane._populate()

    # ---- Commandes ----
    def run_command(self, pane: FilePane, cmd: str):
        if pane.fs is None:
            return
        self._activate(pane)
        handler = {
            "open": self._open, "view": lambda p: self._open(p, "open"),
            "edit": lambda p: self._open(p, "edit"),
            "copy": lambda p: self._transfer(p, move=False),
            "move": lambda p: self._transfer(p, move=True),
            "mkdir": self._mkdir, "rename": self._rename,
            "delete": lambda p: self._delete(p, False),
            "delete_inverse": lambda p: self._delete(p, True),
            "up": lambda p: p.go_up(), "refresh": lambda p: p.reload(),
            "hidden": self._toggle_hidden, "path": self._focus_path,
            "properties": self._properties, "search": self._search,
            "symlink": self._symlink,
            "multirename": self._multirename, "compare": self._compare,
            "compress": self._compress, "extract": self._extract, "checksum": self._checksum,
            "dir_size": self._dir_sizes, "select": lambda p: self._select_pattern(p, True),
            "unselect": lambda p: self._select_pattern(p, False), "invert": self._invert,
            "recycle": self._open_recycle, "restore": self._restore,
        }.get(cmd)
        if handler:
            handler(pane)

    def _toggle_hidden(self, _pane):
        values = self.settings
        values["show_hidden"] = not values["show_hidden"]
        self._save_settings(values)
        for pane in (self.left, self.right):
            pane._populate()
        notify("Fichiers cachés " + ("affichés." if values["show_hidden"] else "masqués."),
               "Explorateur")

    @staticmethod
    def _focus_path(pane):
        pane.path_edit.setFocus()
        pane.path_edit.selectAll()

    def _open(self, pane, mode: str = ""):
        entry = pane.current_entry()
        if entry is None:
            return
        if entry.is_dir:
            pane.navigate(entry.path)
            return
        if pane.fs.kind == "local":
            QDesktopServices.openUrl(QUrl.fromLocalFile(entry.path))
            return
        mode = mode or self.settings["double_click"]
        if mode == "download":
            self._transfer(pane, move=False)
            return
        folder = tempfile.mkdtemp(prefix="qtb-")
        local = os.path.join(folder, entry.name)

        def work():
            sftp = self.ssh.sftp()
            try:
                sftp.get(entry.path, local)
            finally:
                sftp.close()
            return local

        def done(path):
            if mode == "edit":
                self._edits[path] = entry.path
                self.watcher.addPath(path)
                notify(f"Les modifications de « {entry.name} » seront renvoyées au NAS à "
                       "chaque enregistrement.", "Modification en cours")
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

        run_async(work, done, lambda m: show_error(self, m), label=f"Ouverture de {entry.name}")

    def _edited(self, path: str):
        timer = self._edit_timers.get(path)
        if timer is None:
            timer = self._edit_timers[path] = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda p=path: self._upload_edit(p))
        timer.start(800)                # un enregistrement = plusieurs notifications

    def _upload_edit(self, path: str):
        remote = self._edits.get(path)
        if remote is None or not os.path.exists(path):
            return
        if path not in self.watcher.files():
            self.watcher.addPath(path)  # certains éditeurs remplacent le fichier
        mode = self.settings["upload_edits"]
        if mode == "never" or (mode == "ask" and not confirm(
                self, "Fichier modifié", f"Renvoyer « {os.path.basename(path)} » vers "
                f"{remote} ?", "Renvoyer")):
            return

        def done(_):
            notify(f"« {os.path.basename(path)} » renvoyé au NAS.", "Modification", "success")
            for pane in (self.left, self.right):
                if pane.fs is not None and pane.fs.kind == "nas" and \
                        pane.path == posixpath.dirname(remote):
                    pane.reload()

        run_async(self.ssh.upload, done, lambda m: show_error(self, m), path, remote,
                  label="Renvoi du fichier modifié", track=True)

    def _mkdir(self, pane):
        name, ok = QInputDialog.getText(self, "Nouveau dossier", "Nom du dossier :",
                                        text="Nouveau dossier")
        name = name.strip()
        if not ok or not name:
            return
        if "/" in name or (pane.fs.kind == "local" and "\\" in name):
            show_error(self, "Le nom ne doit pas contenir de barre oblique.")
            return
        path = pane.fs.join(pane.path, name)
        run_async(pane.fs.mkdir, lambda _: pane.reload(select=name),
                  lambda m: show_error(self, m), path, label="Nouveau dossier")

    def _rename(self, pane):
        entry = pane.current_entry()
        if entry is None:
            return
        name, ok = QInputDialog.getText(self, "Renommer", "Nouveau nom :", text=entry.name)
        name = name.strip()
        if not ok or not name or name == entry.name:
            return
        if "/" in name or (pane.fs.kind == "local" and "\\" in name):
            show_error(self, "Le nom ne doit pas contenir de barre oblique.")
            return
        dst = pane.fs.join(pane.fs.parent(entry.path), name)
        run_async(pane.fs.rename, lambda _: pane.reload(select=name),
                  lambda m: show_error(self, m), entry.path, dst, label="Renommage")

    # ---- Sélection, tailles, comparaison ----
    def _select_pattern(self, pane, select: bool):
        title = "Sélectionner" if select else "Désélectionner"
        pattern, ok = QInputDialog.getText(self, title, "Masque (plusieurs séparés par « ; ») :",
                                           text="*")
        masks = [m.strip().lower() for m in pattern.split(";") if m.strip()]
        if not ok or not masks:
            return
        names = {e.name for e in pane.entries
                 if any(fnmatch.fnmatch(e.name.lower(), m) for m in masks)}
        pane.select_names(names, QItemSelectionModel.Select if select
                          else QItemSelectionModel.Deselect)

    @staticmethod
    def _invert(pane):
        pane.select_names({e.name for e in pane.entries}, QItemSelectionModel.Toggle)

    def _dir_sizes(self, pane):
        current = pane.current_entry()
        targets = [e for e in pane.selected_entries() if e.is_dir] or (
            [current] if current is not None and current.is_dir else [])
        if not targets:
            return
        fs = pane.fs

        def work():
            out = {}
            for e in targets:
                try:
                    out[e.path] = fs.disk_usage(e.path)
                except files.FileOpError:
                    pass
            return out

        def done(sizes):
            pane.dir_sizes.update(sizes)
            exact = self.settings["exact_sizes"]
            for r in range(pane.table.rowCount()):
                path = pane.table.item(r, 0).data(PATH_ROLE)
                if path in sizes:
                    item = pane.table.item(r, 1)
                    item.setText(fmt_size(sizes[path], exact))
                    item.setData(SORT_ROLE, (0, sizes[path]))
            pane._summarize()
        run_async(work, done, lambda m: show_error(self, m), label="Taille des dossiers")

    def _compare(self, _pane):
        left, right = self.left, self.right
        if left.fs is None or right.fs is None:
            return
        sel_l, sel_r = files.compare_entries(left.entries, right.entries)
        for pane, names in ((left, sel_l), (right, sel_r)):
            pane.table.clearSelection()
            pane.select_names(names)
        notify(f"{len(sel_l)} élément(s) à gauche et {len(sel_r)} à droite sont absents en face, "
               "plus récents ou de taille différente : ils sont sélectionnés (F5 pour copier)."
               if sel_l or sel_r else "Les deux dossiers ont le même contenu.",
               "Comparaison des panneaux")

    # ---- Renommage en lot, archives, empreintes ----
    def _multirename(self, pane):
        entries = pane.selected_entries()
        if not entries:
            return
        dialog = BatchRenameDialog(entries, [e.name for e in pane.entries], self)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            plan = dialog.plan()
        finally:
            dialog.deleteLater()
        fs, folder = pane.fs, pane.path

        def done(count):
            pane.reload()
            notify(f"{count} élément(s) renommé(s).", "Renommage en lot", "success")
        run_async(lambda: files.apply_renames(fs, folder, plan), done,
                  lambda m: (show_error(self, m), pane.reload()), label="Renommage en lot",
                  track=True)

    def _compress(self, pane):
        current = pane.current_entry()
        entries = pane.selected_entries() or ([current] if current is not None else [])
        if not entries:
            return
        if len(entries) == 1:
            stem = entries[0].name if entries[0].is_dir else os.path.splitext(entries[0].name)[0]
        else:
            stem = pane.fs.split(pane.path.rstrip("/\\"))[1] or "archive"
        answer = ask_compress(self, stem or "archive", pane.fs.kind == "nas")
        if answer is None:
            return
        name, fmt = answer

        def done(_):
            pane.reload(select=name)
            notify(f"Archive « {name} » créée.", "Compression", "success")
        run_async(pane.fs.compress, done, lambda m: show_error(self, m), pane.path,
                  [e.name for e in entries], name, fmt, label=f"Compression de {name}",
                  track=True)

    def _extract(self, pane):
        entry = pane.current_entry()
        if entry is None or entry.is_dir or not files.archive_kind(entry.name):
            show_error(self, "Placez-vous sur une archive (zip, 7z, rar, tar, tar.gz…).")
            return
        fs, folder = pane.fs, pane.path

        def work():
            dest = files.unique_path(fs, fs.join(folder, files.archive_stem(entry.name)))
            fs.extract(entry.path, dest)
            return dest

        def done(dest):
            name = fs.split(dest.rstrip("/\\"))[1]
            pane.reload(select=name)
            notify(f"« {entry.name} » extrait dans « {name} ».", "Extraction", "success")
        run_async(work, done, lambda m: show_error(self, m), label=f"Extraction de {entry.name}",
                  track=True)

    def _checksum(self, pane):
        entries = [e for e in pane.selected_entries() if not e.is_dir]
        if entries:
            dialog = ChecksumDialog(pane.fs, entries, self)
            dialog.exec()
            dialog.deleteLater()

    # ---- Corbeille réseau ----
    def _open_recycle(self, pane):
        if pane.fs.kind != "nas":
            return
        path = files.recycle_dir(pane.path, pane.fs.shares)
        if not path:
            show_error(self, "Ce dossier n'est pas dans un dossier partagé.")
            return

        def done(exists):
            if exists:
                pane.navigate(path)
            else:
                notify("La corbeille de ce partage est vide.", "Corbeille réseau")
        run_async(pane.fs.exists, done, lambda m: show_error(self, m), path)

    def _restore(self, pane):
        fs = pane.fs
        targets = [e.path for e in pane.selected_entries()
                   if files.original_path(e.path, fs.shares)]
        if not targets:
            return

        def work():
            done, failed = [], []
            for path in targets:
                try:
                    done.append(fs.restore(path))
                except files.FileOpError as e:
                    failed.append(f"{path} : {e}")
            return done, failed

        def finished(result):
            restored, failed = result
            pane.reload()
            if failed:
                show_error(self, "\n".join(failed[:6]), "Restauration incomplète")
            if restored:
                notify(f"{len(restored)} élément(s) restauré(s) à leur emplacement d'origine.",
                       "Corbeille réseau", "success")
        run_async(work, finished, lambda m: show_error(self, m), label="Restauration",
                  track=True)

    # ---- Suppression ----
    def _delete(self, pane, inverse: bool):
        entries = pane.selected_entries()
        if not entries:
            return
        s = self.settings
        mode = s["delete_mode"]
        if inverse:
            mode = "recycle" if mode == "permanent" else "permanent"
        nas = pane.fs.kind == "nas"
        if mode == "ask":
            mode = ask_delete_mode(self, len(entries), nas)
            if mode is None:
                return
        names = ", ".join(e.name for e in entries[:3]) + ("…" if len(entries) > 3 else "")
        if mode == "permanent":
            if not confirm(self, "Suppression définitive",
                           f"Supprimer définitivement {len(entries)} élément(s) ({names}) ? "
                           "Cette action est irréversible.", "Supprimer définitivement",
                           danger=True):
                return
        elif s["confirm_delete"] and not confirm(
                self, "Corbeille", f"Mettre {len(entries)} élément(s) ({names}) à la "
                f"corbeille{' réseau' if nas else ''} ?", "Mettre à la corbeille"):
            return
        self._run_delete(pane, [e.path for e in entries], mode)

    def _run_delete(self, pane, paths: list[str], mode: str):
        fs = pane.fs

        def work():
            failed, no_bin = [], []
            for path in paths:
                try:
                    (fs.trash if mode == "recycle" else fs.delete)(path)
                except files.RecycleUnavailable:
                    no_bin.append(path)
                except files.FileOpError as e:
                    failed.append(f"{path} : {e}")
            return failed, no_bin

        def done(result):
            failed, no_bin = result
            pane.reload()
            if failed:
                show_error(self, "\n".join(failed[:6]), "Suppression incomplète")
            elif not no_bin:
                notify(f"{len(paths)} élément(s) " + ("mis à la corbeille."
                                                      if mode == "recycle" else "supprimé(s)."),
                       "Suppression", "success")
            if no_bin and confirm(
                    self, "Corbeille indisponible",
                    f"{len(no_bin)} élément(s) ne peuvent pas aller à la corbeille (corbeille "
                    "réseau désactivée pour ce partage, ou élément déjà dans la corbeille). "
                    "Les supprimer définitivement ? Cette action est irréversible.",
                    "Supprimer définitivement", danger=True):
                self._run_delete(pane, no_bin, "permanent")

        run_async(work, done, lambda m: show_error(self, m),
                  label="Suppression", track=len(paths) > 1 or mode == "permanent")

    # ---- Transferts ----
    def dropped(self, pane, paths: list[str], source_id, move: bool):
        source = next((p for p in (self.left, self.right) if id(p) == source_id), None)
        src_fs = source.fs if source is not None else self.local
        self._activate(pane)
        self._start_transfer(src_fs, paths, pane, move, source)

    def _transfer(self, pane, move: bool):
        paths = pane.selected_paths()
        if not paths:
            return
        self._start_transfer(pane.fs, paths, self.other(pane), move, pane)

    def _start_transfer(self, src_fs, paths, dst_pane, move, src_pane=None):
        dst_fs, dst_dir = dst_pane.fs, dst_pane.path
        if dst_fs is None or (dst_fs.kind == "local" and not dst_dir):
            show_error(self, "Choisissez d'abord un dossier de destination.")
            return
        if src_fs.kind == dst_fs.kind and src_pane is not None and src_pane.path == dst_dir:
            show_error(self, "La source et la destination sont le même dossier.")
            return
        s = self.settings
        verb = "Déplacer" if move else "Copier"
        if s["confirm_transfer"] and not confirm(
                self, verb, f"{verb} {len(paths)} élément(s) vers {dst_fs.label} : {dst_dir} ?",
                verb):
            return

        def start(policy):
            opts = files.TransferOptions(move=move, policy=policy,
                                         preserve_times=s["preserve_times"], verify=s["verify"])
            self._run_transfer(src_fs, paths, dst_pane, opts, src_pane)

        if s["conflict_policy"] != "ask":
            start(s["conflict_policy"])
            return
        names = [src_fs.split(p.rstrip("/\\"))[1] for p in paths]

        def decided(conflicts):
            if not conflicts:
                start("overwrite")
                return
            answer = ask_conflict(self, conflicts)
            if answer is None:
                return
            policy, remember = answer
            if remember:
                values = self.settings
                values["conflict_policy"] = policy
                self._save_settings(values)
            start(policy)

        run_async(files.plan_conflicts, decided, lambda m: show_error(self, m),
                  dst_fs, names, dst_dir, label="Vérification de la destination")

    def _run_transfer(self, src_fs, paths, dst_pane, opts, src_pane):
        cancel = threading.Event()
        dst_fs, dst_dir = dst_pane.fs, dst_pane.path
        verb = "Déplacement" if opts.move else "Copie"
        title = f"{verb} vers {dst_fs.label} : {dst_dir}"

        def work(on_line, on_progress):
            def progress(done, total):          # en pour mille : les tailles dépassent 2 Go
                on_progress(int(done * 1000 / total) if total else 0, 1000 if total else 0)
            try:
                return files.transfer(src_fs, paths, dst_fs, dst_dir, opts, on_line, progress,
                                      cancel)
            except files.Cancelled:
                on_line("Annulé : le fichier en cours a été retiré de la destination.")
                return False

        def after(_ok):
            dst_pane.reload()
            if src_pane is not None and opts.move:
                src_pane.reload()

        run_operation(self, title, work, after=after, cancel=cancel.set)

    # ---- Propriétés, liens, recherche ----
    def _properties(self, pane):
        entry = pane.current_entry()
        if entry is None:
            return
        dialog = PropertiesDialog(pane.fs, entry, self.share_state,
                                  self.settings["exact_sizes"], self)
        try:
            dialog.exec()
            changed = dialog.changed
        finally:
            dialog.deleteLater()
        if changed:
            pane.reload()

    def _symlink(self, pane):
        if self.remote is None:
            return
        nas_panes = [p for p in (pane, self.other(pane)) if p.fs is not None
                     and p.fs.kind == "nas"]
        if not nas_panes:
            show_error(self, "Affichez le NAS dans un panneau : les liens symboliques se "
                             "créent sur le NAS.")
            return
        entry = pane.current_entry() if pane.fs.kind == "nas" else None
        target = entry.path if entry else ""
        other = self.other(pane)
        dest = other.path if other.fs is not None and other.fs.kind == "nas" else nas_panes[0].path
        dialog = SymlinkDialog(self.remote, target, dest, self.share_state, self)
        try:
            created = dialog.exec() == SymlinkDialog.Accepted
            link = dialog.link_path()
        finally:
            dialog.deleteLater()
        if created:
            notify(f"Lien créé : {link}", "Lien symbolique", "success")
            for p in (self.left, self.right):
                if p.fs is not None and p.fs.kind == "nas" and p.path == posixpath.dirname(link):
                    p.reload(select=posixpath.basename(link))

    def _search(self, pane):
        if not pane.path:
            show_error(self, "Ouvrez d'abord un dossier.")
            return
        dialog = SearchDialog(pane.fs, pane.path, self)
        dialog.reveal.connect(lambda path: pane.navigate(
            pane.fs.parent(path), select=pane.fs.split(path)[1]))
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()

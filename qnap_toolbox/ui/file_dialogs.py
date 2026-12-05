"""Fenêtres de l'explorateur de fichiers : réglages, conflits, suppression, propriétés,
liens symboliques, recherche."""

import posixpath
import re
import stat as st
from datetime import datetime

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..qnap import files, shares
from ..qnap.diskusage import human_size
from ..workers import run_async
from . import style
from .widgets import dim_label, fit_columns, setup_table, show_error, status_item

EXPLORER_DEFAULTS = {
    # Affichage
    "show_hidden": False, "show_system": False, "folders_first": True,
    "exact_sizes": False, "show_owner": True, "show_perms": True,
    # Suppression : recycle | permanent | ask
    "delete_mode": "recycle", "confirm_delete": True,
    # Transferts : ask | overwrite | skip | rename | newer
    "conflict_policy": "ask", "confirm_transfer": False, "preserve_times": True,
    "verify": False,
    # Ouverture : open | edit | download ; renvoi des modifications : ask | auto | never
    "double_click": "edit", "upload_edits": "ask",
    # Démarrage
    "left": "local", "right": "nas", "remember_paths": True, "local_home": "",
    "nas_home": "/share", "admin_default": False,
    # Mémoire (non affichée)
    "paths": {}, "bookmarks": {"local": [], "nas": []},
}

DELETE_MODES = [("recycle", "Corbeille (réseau sur le NAS, Windows sur le PC)"),
                ("permanent", "Suppression définitive"), ("ask", "Demander à chaque fois")]
CONFLICTS = [("ask", "Demander"), ("overwrite", "Écraser"), ("skip", "Ignorer"),
             ("rename", "Renommer la copie"), ("newer", "Écraser si plus récent")]
DOUBLE_CLICK = [("edit", "Ouvrir et renvoyer les modifications au NAS"),
                ("open", "Ouvrir une copie (lecture)"),
                ("download", "Télécharger dans le panneau opposé")]
UPLOAD_EDITS = [("ask", "Demander"), ("auto", "Automatiquement"), ("never", "Jamais")]
SIDES = [("local", "Ce PC"), ("nas", "NAS")]


def explorer_settings(config) -> dict:
    merged = dict(EXPLORER_DEFAULTS)
    merged.update(config.get("explorer") or {})
    return merged


def fmt_size(n: int, exact: bool) -> str:
    return f"{n:,} o".replace(",", " ") if exact else human_size(n)


def fmt_date(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M") if ts else ""


def _combo(choices, current) -> QComboBox:
    box = QComboBox()
    for value, label in choices:
        box.addItem(label, value)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


def _buttons(dialog, ok_text="Enregistrer") -> QDialogButtonBox:
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(ok_text)
    box.button(QDialogButtonBox.Cancel).setText("Annuler")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


class ExplorerSettingsDialog(QDialog):
    """Réglages de l'explorateur (enregistrés dans la clé `explorer` de la configuration)."""

    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.settings = dict(settings)
        self.setWindowTitle("Réglages de l'explorateur")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        self.checks, self.combos, self.edits = {}, {}, {}

        def page(*groups):
            w = QWidget()
            v = QVBoxLayout(w)
            for g in groups:
                v.addWidget(g)
            v.addStretch()
            return w

        def group(title, rows):
            box = QGroupBox(title)
            form = QFormLayout(box)
            for key, label, kind, extra in rows:
                if kind == "check":
                    w = self.checks[key] = QCheckBox(label)
                    w.setChecked(bool(self.settings[key]))
                    if extra:
                        w.setToolTip(extra)
                    form.addRow(w)
                elif kind == "combo":
                    w = self.combos[key] = _combo(extra, self.settings[key])
                    form.addRow(label, w)
                else:
                    w = self.edits[key] = QLineEdit(str(self.settings[key]))
                    w.setPlaceholderText(extra)
                    form.addRow(label, w)
            return box

        tabs.addTab(page(group("Liste des fichiers", [
            ("show_hidden", "Afficher les fichiers cachés (Ctrl+H)", "check",
             "Fichiers commençant par un point, et fichiers cachés de Windows."),
            ("show_system", "Afficher les dossiers techniques de QTS", "check",
             "@Recycle, .@__thumb, .@upload_cache, .streams…"),
            ("folders_first", "Dossiers en premier", "check", ""),
            ("exact_sizes", "Tailles exactes en octets", "check", ""),
            ("show_perms", "Colonne Droits", "check", ""),
            ("show_owner", "Colonne Propriétaire", "check", ""),
        ])), "Affichage")
        tabs.addTab(page(
            group("Suppression", [
                ("delete_mode", "Suppr ou F8", "combo", DELETE_MODES),
                ("confirm_delete", "Confirmer avant de mettre à la corbeille", "check",
                 "La suppression définitive est toujours confirmée."),
            ]),
            QLabel("Maj+Suppr fait l'inverse : définitif si Suppr met à la corbeille, "
                   "corbeille sinon."),
        ), "Suppression")
        tabs.addTab(page(group("Copie et déplacement", [
            ("conflict_policy", "Si l'élément existe déjà", "combo", CONFLICTS),
            ("confirm_transfer", "Confirmer avant chaque copie ou déplacement", "check", ""),
            ("preserve_times", "Conserver les dates de modification", "check", ""),
            ("verify", "Vérifier la taille de chaque fichier après transfert", "check", ""),
        ])), "Transferts")
        tabs.addTab(page(group("Fichiers du NAS", [
            ("double_click", "Double-clic ou Entrée", "combo", DOUBLE_CLICK),
            ("upload_edits", "Renvoyer un fichier modifié", "combo", UPLOAD_EDITS),
        ])), "Ouverture")
        tabs.addTab(page(group("Au démarrage", [
            ("left", "Panneau de gauche", "combo", SIDES),
            ("right", "Panneau de droite", "combo", SIDES),
            ("remember_paths", "Rouvrir les derniers dossiers", "check", ""),
            ("local_home", "Dossier du PC par défaut", "edit", "Dossier personnel"),
            ("nas_home", "Dossier du NAS par défaut", "edit", "/share"),
        ]), group("Sécurité", [
            ("admin_default", "Démarrer en mode administrateur (sudo)", "check",
             "Les opérations sur le NAS passent par sudo dès l'ouverture."),
        ])), "Démarrage")
        layout.addWidget(_buttons(self))

    def values(self) -> dict:
        out = dict(self.settings)
        out.update({k: w.isChecked() for k, w in self.checks.items()})
        out.update({k: w.currentData() for k, w in self.combos.items()})
        out.update({k: w.text().strip() for k, w in self.edits.items()})
        out["nas_home"] = out["nas_home"] or "/share"
        return out


def ask_conflict(parent, names: list[str]) -> tuple[str, bool] | None:
    """(politique, retenir) ou None si annulé."""
    box = QMessageBox(parent)
    box.setWindowTitle("Éléments déjà présents")
    box.setIcon(QMessageBox.Question)
    shown = "\n".join(f"• {n}" for n in names[:8])
    more = f"\n… et {len(names) - 8} autre(s)" if len(names) > 8 else ""
    box.setText(f"{len(names)} élément(s) existent déjà à destination :\n{shown}{more}\n\n"
                "Les dossiers sont fusionnés ; que faire des fichiers en double ?")
    remember = QCheckBox("Retenir ce choix (modifiable dans les réglages)")
    box.setCheckBox(remember)
    choices = {}
    for policy, label in (("overwrite", "Écraser"), ("newer", "Si plus récent"),
                          ("rename", "Renommer"), ("skip", "Ignorer")):
        choices[box.addButton(label, QMessageBox.AcceptRole)] = policy
    cancel = box.addButton("Annuler", QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    policy = choices.get(box.clickedButton())
    return (policy, remember.isChecked()) if policy else None


def ask_delete_mode(parent, count: int, nas: bool) -> str | None:
    box = QMessageBox(parent)
    box.setWindowTitle("Supprimer")
    box.setIcon(QMessageBox.Question)
    box.setText(f"Que faire des {count} élément(s) sélectionné(s) ?")
    recycle = box.addButton("Corbeille réseau" if nas else "Corbeille", QMessageBox.AcceptRole)
    permanent = box.addButton("Supprimer définitivement", QMessageBox.DestructiveRole)
    style.set_kind(permanent, "danger")
    cancel = box.addButton("Annuler", QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    return {recycle: "recycle", permanent: "permanent"}.get(box.clickedButton())


# ---------------------------------------------------------------------------
# Propriétés
# ---------------------------------------------------------------------------

class PermissionGrid(QWidget):
    """Cases rwx propriétaire / groupe / autres, avec le mode octal."""

    changed = Signal()
    BITS = [(st.S_IRUSR, st.S_IWUSR, st.S_IXUSR), (st.S_IRGRP, st.S_IWGRP, st.S_IXGRP),
            (st.S_IROTH, st.S_IWOTH, st.S_IXOTH)]

    def __init__(self, mode: int, parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        for col, text in enumerate(("Lecture", "Écriture", "Exécution / traverser"), 1):
            grid.addWidget(QLabel(text), 0, col)
        self.boxes = []
        for row, (who, bits) in enumerate(zip(("Propriétaire", "Groupe", "Autres"),
                                              self.BITS, strict=True), 1):
            grid.addWidget(QLabel(who), row, 0)
            for col, bit in enumerate(bits, 1):
                box = QCheckBox()
                box.setAccessibleName(f"{who} : {grid.itemAtPosition(0, col).widget().text()}")
                box.setChecked(bool(mode & bit))
                box.toggled.connect(self._sync)
                grid.addWidget(box, row, col)
                self.boxes.append((box, bit))
        self.extra = mode & 0o7000
        self.octal = QLabel()
        self.octal.setFont(style.mono_font(10))
        grid.addWidget(self.octal, 4, 0, 1, 4)
        self._sync()

    def mode(self) -> int:
        return self.extra | sum(bit for box, bit in self.boxes if box.isChecked())

    def _sync(self):
        self.octal.setText(f"Mode : {self.mode():04o}  ({st.filemode(self.mode())[1:]})")
        self.changed.emit()


class PropertiesDialog(QDialog):
    """Propriétés d'un élément : général, droits Unix, ACL, accès par protocole."""

    def __init__(self, fs, entry: files.Entry, state: "shares.ShareState | None",
                 exact_sizes: bool, parent=None):
        super().__init__(parent)
        self.fs, self.entry, self.state = fs, entry, state
        self.changed = False
        self.setWindowTitle(f"Propriétés — {entry.name}")
        self.setMinimumSize(620, 460)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        general = QWidget()
        form = QFormLayout(general)
        kind = "Lien symbolique" if entry.is_link else "Dossier" if entry.is_dir else "Fichier"
        path = QLineEdit(entry.path)
        path.setReadOnly(True)
        form.addRow("Emplacement", path)
        form.addRow("Type", QLabel(kind + (f" → {entry.link}" if entry.is_link else "")))
        self.size_label = QLabel("—" if entry.is_dir else fmt_size(entry.size, exact_sizes))
        size_row = QHBoxLayout()
        size_row.addWidget(self.size_label)
        if entry.is_dir:
            calc = QPushButton("Calculer")
            calc.clicked.connect(lambda: self._calc_size(calc, exact_sizes))
            size_row.addWidget(calc)
        size_row.addStretch()
        form.addRow("Taille", size_row)
        form.addRow("Modifié", QLabel(fmt_date(entry.mtime)))
        if fs.kind == "nas":
            form.addRow("Propriétaire", QLabel(f"{entry.owner} : {entry.group}"))
            found = files.share_of(entry.path, fs.shares)
            form.addRow("Dossier partagé", QLabel(found[0] if found else "aucun"))
            form.addRow("Protection", QLabel(
                "Volume, partage ou dossier système : ni suppression ni déplacement"
                if files.is_protected(entry.path) else "Modifiable"))
        tabs.addTab(general, "Général")

        if fs.kind == "nas":
            tabs.addTab(self._perm_tab(), "Droits Unix")
            tabs.addTab(AclTab(fs, entry, state, self), "ACL")
            if state is not None:
                share = shares.share_for_path(entry.path, state.shares)
                if share is not None:
                    tabs.addTab(protocol_table(share, state), f"Accès au partage {share.name}")
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("Fermer")
        close.rejected.connect(self.reject)
        layout.addWidget(close)

    def _calc_size(self, button, exact):
        button.setEnabled(False)
        self.size_label.setText("Calcul…")
        run_async(self.fs.disk_usage,
                  lambda n: self.size_label.setText(fmt_size(n, exact)),
                  lambda m: self.size_label.setText(f"Indisponible ({m})"), self.entry.path)

    def _perm_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.grid = PermissionGrid(self.entry.mode)
        v.addWidget(self.grid)
        self.recursive = QCheckBox("Appliquer aussi à tout le contenu (récursif)")
        self.recursive.setVisible(self.entry.is_dir)
        v.addWidget(self.recursive)
        row = QHBoxLayout()
        self.owner = QComboBox()
        self.owner.setEditable(True)
        self.group = QComboBox()
        self.group.setEditable(True)
        if self.state is not None:
            self.owner.addItems(sorted(self.state.accounts.users) + ["admin", "root"])
            self.group.addItems(sorted(self.state.accounts.groups))
        self.owner.setCurrentText(self.entry.owner)
        self.group.setCurrentText(self.entry.group)
        row.addWidget(QLabel("Propriétaire"))
        row.addWidget(self.owner, 1)
        row.addWidget(QLabel("Groupe"))
        row.addWidget(self.group, 1)
        v.addLayout(row)
        note = dim_label("Changer de propriétaire exige le mode administrateur. Les droits "
                         "des dossiers partagés (onglet Dossiers partagés) s'ajoutent aux "
                         "droits Unix.")
        v.addWidget(note)
        apply_row = QHBoxLayout()
        apply_row.addStretch()
        self.apply_btn = QPushButton("Appliquer")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self._apply)
        apply_row.addWidget(self.apply_btn)
        v.addLayout(apply_row)
        v.addStretch()
        return w

    def _apply(self):
        mode, recursive = self.grid.mode(), self.recursive.isChecked()
        owner, group = self.owner.currentText().strip(), self.group.currentText().strip()
        chown = (owner, group) != (self.entry.owner, self.entry.group)
        if chown and not self.fs.admin:
            show_error(self, "Changer de propriétaire exige le mode administrateur.")
            return
        if not shares.ACCOUNT_RE.match(owner) or (group and not shares.ACCOUNT_RE.match(group)):
            show_error(self, "Nom de propriétaire ou de groupe invalide.")
            return

        def work():
            if mode != (self.entry.mode & 0o7777) or recursive:
                self.fs.chmod(self.entry.path, mode, recursive)
            if chown:
                self.fs.chown(self.entry.path, owner, group, recursive)
            return True

        def done(_):
            self.apply_btn.setEnabled(True)
            self.changed = True
            QMessageBox.information(self, "Droits", "Droits appliqués.")

        def failed(message):
            self.apply_btn.setEnabled(True)
            show_error(self, message)

        self.apply_btn.setEnabled(False)
        run_async(work, done, failed, label="Droits", track=True)


def protocol_table(share: "shares.Share", state: "shares.ShareState") -> QWidget:
    """Tableau comptes × protocoles pour un partage."""
    w = QWidget()
    v = QVBoxLayout(w)
    table = QTableWidget()
    headers = ["Compte"] + [label for _k, label, _a in shares.PROTOCOLS]
    setup_table(table, headers, status_cols=range(1, len(headers)))
    users = sorted(state.accounts.users, key=str.lower)
    table.setRowCount(len(users))
    for row, user in enumerate(users):
        table.setItem(row, 0, _plain(user))
        access = shares.protocol_access(share, user, state.accounts, state.services,
                                        state.privileges)
        for col, (key, _l, _a) in enumerate(shares.PROTOCOLS, 1):
            code = access[key]
            table.setItem(row, col, status_item(shares.ACCESS_LABEL[code],
                                                shares.ACCESS_TONE[code]))
    fit_columns(table, 220)
    v.addWidget(table)
    v.addWidget(dim_label("Droit effectif = droit sur le partage (refus > lecture/écriture > "
                          "lecture), limité par le service et par les privilèges "
                          "d'application de chaque compte. Les administrateurs ne sont "
                          "jamais restreints par application."))
    return w


def _plain(text):
    return QTableWidgetItem(text)


# ---------------------------------------------------------------------------
# Lien symbolique
# ---------------------------------------------------------------------------

class SymlinkDialog(QDialog):
    """Création simplifiée d'un lien symbolique sur le NAS, avec sa visibilité prévue
    pour chaque protocole."""

    def __init__(self, fs, target: str, dest_dir: str, state, parent=None):
        super().__init__(parent)
        self.fs, self.state = fs, state
        self.setWindowTitle("Créer un lien symbolique")
        self.setMinimumWidth(640)
        layout = QVBoxLayout(self)
        layout.addWidget(dim_label(
            "Un lien symbolique fait apparaître un dossier (ou un fichier) à un autre "
            "endroit sans le copier : par exemple un dossier d'un autre volume dans "
            "votre partage Public."))
        form = QFormLayout()
        self.target = QLineEdit(target)
        self.target.setFont(style.mono_font(9.5))
        self.dest = QLineEdit(dest_dir)
        self.dest.setFont(style.mono_font(9.5))
        self.name = QLineEdit(posixpath.basename(target.rstrip("/")))
        form.addRow("Cible (ce qui sera affiché)", self.target)
        form.addRow("Créer dans le dossier", self.dest)
        form.addRow("Nom du lien", self.name)
        layout.addLayout(form)
        self.table = QTableWidget()
        setup_table(self.table, ["Protocole", "Visible", "Explication"], status_cols=(1,))
        self.table.setMinimumHeight(180)
        layout.addWidget(self.table)
        for edit in (self.target, self.dest, self.name):
            edit.textChanged.connect(self._diagnose)
        box = _buttons(self, "Créer le lien")
        box.accepted.disconnect()
        box.accepted.connect(self._create)
        layout.addWidget(box)
        self._diagnose()

    def link_path(self) -> str:
        return posixpath.join(self.dest.text().strip(), self.name.text().strip())

    def _diagnose(self):
        if self.state is None:
            self.table.setRowCount(1)
            self.table.setItem(0, 0, _plain("—"))
            self.table.setItem(0, 2, _plain("Droits des partages en cours de lecture…"))
            return
        rows = shares.symlink_visibility(self.link_path(), self.target.text().strip(),
                                         self.state.shares, self.state.smb_global,
                                         self.state.services, self.state.ftp_show_symlinks)
        self.table.setRowCount(len(rows))
        for r, (proto, ok, why) in enumerate(rows):
            self.table.setItem(r, 0, _plain(proto))
            label, tone = {True: ("Oui", "ok"), False: ("Non", "error"),
                           None: ("À vérifier", "warn")}[ok]
            self.table.setItem(r, 1, status_item(label, tone))
            item = _plain(why)
            item.setToolTip(why)
            self.table.setItem(r, 2, item)
        fit_columns(self.table, 420)

    def _create(self):
        target, name = self.target.text().strip(), self.name.text().strip()
        if not target.startswith("/") or not name or "/" in name:
            show_error(self, "Indiquez une cible absolue (/share/…) et un nom sans « / ».")
            return
        link = self.link_path()

        def work():
            if not self.fs.exists(target):
                raise files.FileOpError(f"La cible « {target} » n'existe pas.")
            self.fs.symlink(target, link)
            return True

        def failed(message):
            self.setEnabled(True)
            show_error(self, message)

        self.setEnabled(False)
        run_async(work, lambda _: self.accept(), failed, label="Lien symbolique", track=True)


# ---------------------------------------------------------------------------
# Recherche
# ---------------------------------------------------------------------------

class SearchDialog(QDialog):
    """Recherche récursive par nom (motif * ?) ; double-clic = afficher dans le panneau."""

    reveal = Signal(str)

    def __init__(self, fs, root: str, parent=None):
        super().__init__(parent)
        self.fs = fs
        self.setWindowTitle("Rechercher")
        self.setMinimumSize(640, 440)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.root = QLineEdit(root)
        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText("*.mkv, rapport*, *vacances*")
        form.addRow("Dans", self.root)
        form.addRow("Nom", self.pattern)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.status = dim_label("", wrap=False)
        row.addWidget(self.status, 1)
        self.go = QPushButton("Rechercher")
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self._search)
        row.addWidget(self.go)
        layout.addLayout(row)
        self.results = QListWidget()
        self.results.setFont(style.mono_font(9.5))
        self.results.itemActivated.connect(lambda item: self.reveal.emit(item.text()))
        layout.addWidget(self.results)
        self.pattern.returnPressed.connect(self._search)

    def _search(self):
        pattern = self.pattern.text().strip()
        if not pattern:
            return
        if "*" not in pattern and "?" not in pattern:
            pattern = f"*{pattern}*"
        self.go.setEnabled(False)
        self.status.setText("Recherche…")
        self.results.clear()

        def done(found):
            self.go.setEnabled(True)
            self.results.addItems(found)
            self.status.setText(f"{len(found)} résultat(s)" + (" (limite atteinte)"
                                                              if len(found) >= 500 else "")
                                + " — double-clic pour l'afficher")

        def failed(message):
            self.go.setEnabled(True)
            self.status.setText(f"Échec : {message}")

        run_async(self.fs.search, done, failed, self.root.text().strip(), pattern,
                  label="Recherche de fichiers")



# ---------------------------------------------------------------------------
# ACL POSIX (onglet des propriétés)
# ---------------------------------------------------------------------------

ACL_PERMS = [("rwx", "Lecture et écriture"), ("r-x", "Lecture seule"), ("---", "Aucun accès")]
ACL_KIND = {"user": "Utilisateur", "group": "Groupe", "mask": "Masque", "other": "Autres"}
ACL_OFF = ("Les ACL sont désactivées sur ce volume (monté sans ACL). Activez les permissions "
           "avancées des dossiers dans QTS (Panneau de configuration ▸ Privilèges ▸ Dossiers "
           "partagés ▸ Permissions avancées) pour donner des droits par compte sur un "
           "sous-dossier. En attendant, les droits du partage et les droits Unix s'appliquent.")


class AclTab(QWidget):
    """Droits par compte (ACL POSIX) : lecture, ajout, retrait, héritage, récursivité."""

    def __init__(self, fs, entry: files.Entry, state, parent=None):
        super().__init__(parent)
        self.fs, self.entry, self.state = fs, entry, state
        self.before: list[files.AclEntry] = []
        self.entries: list[files.AclEntry] = []
        layout = QVBoxLayout(self)
        self.info = dim_label("Lecture…")
        layout.addWidget(self.info)
        self.table = QTableWidget()
        setup_table(self.table, ["Portée", "Type", "Nom", "Droits"])
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_user = QPushButton("Ajouter un utilisateur…")
        self.add_user.clicked.connect(lambda: self._add("user"))
        self.add_group = QPushButton("Ajouter un groupe…")
        self.add_group.clicked.connect(lambda: self._add("group"))
        self.remove = QPushButton("Retirer")
        self.remove.clicked.connect(self._remove)
        for w in (self.add_user, self.add_group, self.remove):
            row.addWidget(w)
        row.addStretch()
        layout.addLayout(row)
        self.inherit = QCheckBox("Valable aussi pour les éléments créés ensuite (héritage)")
        self.inherit.setChecked(entry.is_dir)
        self.inherit.setVisible(entry.is_dir)
        self.recursive = QCheckBox("Appliquer aux sous-dossiers et fichiers existants")
        self.recursive.setVisible(entry.is_dir)
        layout.addWidget(self.inherit)
        layout.addWidget(self.recursive)
        self.apply_btn = QPushButton("Appliquer les ACL")
        style.set_kind(self.apply_btn, "primary")
        self.apply_btn.clicked.connect(self._apply)
        layout.addWidget(self.apply_btn)
        self._set_editable(False)
        self.reload()

    def _set_editable(self, on: bool):
        for w in (self.add_user, self.add_group, self.remove, self.apply_btn, self.inherit,
                  self.recursive):
            w.setEnabled(on)

    def reload(self):
        def load(fs=self.fs, path=self.entry.path):
            return fs.acl(path), fs.acl_supported(path)
        run_async(load, self._show, lambda m: self.info.setText(f"Indisponible : {m}"))

    def _show(self, result):
        text, supported = result
        self.before = files.parse_acl(text)
        self._fill([files.AclEntry(e.kind, e.name, e.perms, e.default) for e in self.before])
        self.info.setText(ACL_OFF if not supported else
                          "Droits accordés en plus des droits Unix et de ceux du partage. Le "
                          "masque limite les droits des utilisateurs et groupes nommés.")
        self._set_editable(supported)

    def _fill(self, entries):
        self.entries = entries
        self.table.setRowCount(len(entries))
        for r, e in enumerate(entries):
            scope = "Héritage" if e.default else "Accès"
            name = e.name or {"user": "(propriétaire)", "group": "(groupe propriétaire)"}.get(
                e.kind, "")
            self.table.setItem(r, 0, QTableWidgetItem(scope))
            self.table.setItem(r, 1, QTableWidgetItem(ACL_KIND.get(e.kind, e.kind)))
            self.table.setItem(r, 2, QTableWidgetItem(name))
            self.table.removeCellWidget(r, 3)
            if e.name:
                combo = QComboBox()
                for perms, label in ACL_PERMS:
                    combo.addItem(label, perms)
                if combo.findData(e.perms) < 0:
                    combo.addItem(e.perms, e.perms)
                combo.setCurrentIndex(combo.findData(e.perms))
                combo.currentIndexChanged.connect(
                    lambda _i, c=combo, x=e: setattr(x, "perms", c.currentData()))
                self.table.setCellWidget(r, 3, combo)
            else:
                item = QTableWidgetItem(e.perms)
                item.setFont(style.mono_font(9))
                self.table.setItem(r, 3, item)
        fit_columns(self.table)

    def _add(self, kind: str):
        from PySide6.QtWidgets import QInputDialog
        names = []
        if self.state is not None:
            names = sorted(self.state.accounts.users) if kind == "user" \
                else sorted(self.state.accounts.groups)
        label = "Compte" if kind == "user" else "Groupe"
        name, ok = QInputDialog.getItem(self, f"Ajouter un {label.lower()}", label, names, 0,
                                        True)
        name = name.strip()
        if not ok or not name:
            return
        new = [files.AclEntry(kind, name, "r-x")]
        if self.entry.is_dir and self.inherit.isChecked():
            new.append(files.AclEntry(kind, name, "r-x", default=True))
        keys = {e.key for e in self.entries}
        self._fill([*self.entries, *(e for e in new if e.key not in keys)])

    def _remove(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        drop = {self.entries[r].key for r in rows if self.entries[r].name}
        # retirer un compte retire aussi son entrée d'héritage
        names = {k.removeprefix("d:") for k in drop}
        self._fill([e for e in self.entries if e.key.removeprefix("d:") not in names])

    def _apply(self):
        modify, remove = files.acl_changes(self.before, self.entries)
        if not modify and not remove:
            return
        self._set_editable(False)
        self.info.setText("Application…")
        run_async(self.fs.set_acl, lambda _: self.reload(),
                  lambda m: (show_error(self, m), self.reload()), self.entry.path, modify,
                  remove, self.entry.is_dir and self.recursive.isChecked())


# ---------------------------------------------------------------------------
# Renommage en lot, compression, empreintes
# ---------------------------------------------------------------------------

class BatchRenameDialog(QDialog):
    """Renommage en lot avec aperçu (masques [N] [E] [C], rechercher/remplacer, casse)."""

    def __init__(self, entries: list[files.Entry], existing: list[str], parent=None):
        super().__init__(parent)
        self.items = [(e.name, e.is_dir) for e in entries]
        self.existing = existing
        self.setWindowTitle(f"Renommer {len(entries)} élément(s)")
        self.setMinimumSize(720, 520)
        layout = QVBoxLayout(self)
        form = QGridLayout()
        self.name_mask = QLineEdit("[N]")
        self.ext_mask = QLineEdit("[E]")
        self.search = QLineEdit()
        self.replace = QLineEdit()
        self.regex = QCheckBox("Expression régulière")
        self.case = QComboBox()
        for key, label in zip(files.CASES, ("Inchangée", "minuscules", "MAJUSCULES",
                                            "Première Lettre En Majuscule"), strict=True):
            self.case.addItem(label, key)
        self.start, self.step, self.digits = QSpinBox(), QSpinBox(), QSpinBox()
        self.start.setRange(0, 999999)
        self.start.setValue(1)
        self.step.setRange(1, 1000)
        self.digits.setRange(1, 9)
        form.addWidget(QLabel("Nom"), 0, 0)
        form.addWidget(self.name_mask, 0, 1)
        form.addWidget(QLabel("Extension"), 0, 2)
        form.addWidget(self.ext_mask, 0, 3)
        form.addWidget(QLabel("Rechercher"), 1, 0)
        form.addWidget(self.search, 1, 1)
        form.addWidget(QLabel("Remplacer par"), 1, 2)
        form.addWidget(self.replace, 1, 3)
        form.addWidget(self.regex, 2, 1)
        form.addWidget(QLabel("Casse"), 2, 2)
        form.addWidget(self.case, 2, 3)
        counter = QHBoxLayout()
        for label, w in (("Compteur [C] : début", self.start), ("pas", self.step),
                         ("chiffres", self.digits)):
            counter.addWidget(QLabel(label))
            counter.addWidget(w)
        counter.addStretch()
        layout.addLayout(form)
        layout.addLayout(counter)
        layout.addWidget(dim_label("[N] nom sans extension · [E] extension · [C] compteur. "
                                   "Exemple : « Vacances [C] » avec 2 chiffres donne "
                                   "« Vacances 01.jpg », « Vacances 02.jpg »…"))
        self.table = QTableWidget()
        setup_table(self.table, ["Nom actuel", "Nouveau nom", ""], status_cols=(2,))
        layout.addWidget(self.table, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Renommer")
        style.set_kind(self.buttons.button(QDialogButtonBox.Ok), "primary")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for w in (self.name_mask, self.ext_mask, self.search, self.replace):
            w.textChanged.connect(self._preview)
        for w in (self.start, self.step, self.digits):
            w.valueChanged.connect(self._preview)
        self.regex.toggled.connect(self._preview)
        self.case.currentIndexChanged.connect(self._preview)
        self._preview()

    def plan(self) -> list[tuple[str, str]]:
        return files.rename_plan(self.items, self.name_mask.text(), self.ext_mask.text(),
                                 self.search.text(), self.replace.text(), self.regex.isChecked(),
                                 self.case.currentData(), self.start.value(), self.step.value(),
                                 self.digits.value())

    def _preview(self):
        ok_button = self.buttons.button(QDialogButtonBox.Ok)
        try:
            plan = self.plan()
        except re.error as e:           # expression régulière en cours de saisie
            ok_button.setEnabled(False)
            self.table.setRowCount(0)
            self.setWindowTitle(f"Expression invalide : {e}")
            return
        self.setWindowTitle(f"Renommer {len(plan)} élément(s)")
        errors = files.plan_errors(plan, self.existing)
        self.table.setRowCount(len(plan))
        for r, (old, new) in enumerate(plan):
            self.table.setItem(r, 0, QTableWidgetItem(old))
            self.table.setItem(r, 1, QTableWidgetItem(new))
            problem = errors.get(old, "")
            self.table.setItem(r, 2, status_item(problem or ("inchangé" if old == new else "ok"),
                                                 "error" if problem else
                                                 "neutral" if old == new else "ok"))
        fit_columns(self.table)
        ok_button.setEnabled(not errors and any(o != n for o, n in plan))


def ask_compress(parent, default_stem: str, nas: bool) -> tuple[str, str] | None:
    """(nom de l'archive, format) ou None."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Compresser")
    form = QFormLayout(dialog)
    fmt = QComboBox()
    for key in ("zip", "tar.gz", "7z") if nas else ("zip", "tar.gz"):
        fmt.addItem(key, key)
    name = QLineEdit(default_stem + ".zip")
    form.addRow("Format", fmt)
    form.addRow("Nom de l'archive", name)
    form.addRow(dim_label("Sur le NAS, l'archive est créée sur place : rien ne transite par "
                          "le PC." if nas else "L'archive est créée dans le dossier courant."))

    def retype():
        stem = files.archive_stem(name.text().strip()) or default_stem
        name.setText(stem + files.ARCHIVE_FORMATS[fmt.currentData()])
    fmt.currentIndexChanged.connect(retype)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("Compresser")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    try:
        if dialog.exec() != QDialog.Accepted or not name.text().strip():
            return None
        return name.text().strip(), fmt.currentData()
    finally:
        dialog.deleteLater()


class ChecksumDialog(QDialog):
    """Empreintes SHA-256 des fichiers sélectionnés, à comparer à une valeur attendue."""

    def __init__(self, fs, entries: list[files.Entry], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Empreintes SHA-256")
        self.setMinimumSize(760, 320)
        layout = QVBoxLayout(self)
        self.table = QTableWidget()
        setup_table(self.table, ["Fichier", "SHA-256"])
        self.table.setRowCount(len(entries))
        for r, e in enumerate(entries):
            self.table.setItem(r, 0, QTableWidgetItem(e.name))
            self.table.setItem(r, 1, QTableWidgetItem("Calcul…"))
        layout.addWidget(self.table, 1)
        self.expected = QLineEdit()
        self.expected.setPlaceholderText("Coller l'empreinte attendue pour la comparer…")
        self.expected.textChanged.connect(self._match)
        layout.addWidget(self.expected)
        self.verdict = QLabel("")
        layout.addWidget(self.verdict)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        copy = buttons.addButton("Copier", QDialogButtonBox.ActionRole)
        copy.clicked.connect(self._copy)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.sums: dict[int, str] = {}
        for r, e in enumerate(entries):
            run_async(fs.checksum, lambda h, r=r: self._got(r, h),
                      lambda m, r=r: self._got(r, f"Erreur : {m}"), e.path,
                      label=f"Empreinte de {e.name}")

    def _got(self, row: int, digest: str):
        self.sums[row] = digest
        item = QTableWidgetItem(digest)
        item.setFont(style.mono_font(9))
        self.table.setItem(row, 1, item)
        fit_columns(self.table, 600)
        self._match()

    def _match(self):
        want = self.expected.text().strip().lower()
        if not want:
            self.verdict.setText("")
            return
        hit = [self.table.item(r, 0).text() for r, h in self.sums.items() if h.lower() == want]
        self.verdict.setText(f"Identique : {', '.join(hit)}" if hit
                             else "Aucun fichier ne correspond à cette empreinte.")
        style.set_tone(self.verdict, "ok" if hit else "error")

    def _copy(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText("\n".join(
            f"{h}  {self.table.item(r, 0).text()}" for r, h in sorted(self.sums.items())))

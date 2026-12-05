"""Dossiers partagés (création, propriétés, droits, suppression) et droits effectifs par
protocole (SMB, FTP, File Station / Qfile, WebDAV).

Toute modification passe par `qcli_sharedfolder`, l'outil officiel de QTS : le panneau de
configuration, Samba, QuFTP et File Station restent cohérents.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...qnap import shares
from ...workers import run_async
from .. import style
from ..widgets import (
    SelectionBar,
    confirm,
    dim_label,
    fit_columns,
    mono_item,
    notify,
    setup_table,
    show_error,
    status_item,
)
from . import BasePage

PERM_CHOICES = [("", "—"), ("R", "Lecture seule"), ("W", "Lecture/écriture"), ("I", "Refusé")]
GUEST_CHOICES = [("deny", "Refusé"), ("ro", "Lecture seule"), ("rw", "Lecture/écriture")]
GUEST_CHOICES_KEYS = {k for k, _l in GUEST_CHOICES}
GUEST_TONE = {"rw": "error", "ro": "warn"}


def _yes_no(flag: bool, tone_yes="ok") -> QTableWidgetItem:
    return status_item("Oui" if flag else "Non", tone_yes if flag else "neutral")


class ShareDialog(QDialog):
    """Création (avec volume) ou modification des propriétés d'un dossier partagé."""

    def __init__(self, share: "shares.Share | None", volumes: list[dict], parent=None):
        super().__init__(parent)
        self.share = share
        self.setWindowTitle("Nouveau dossier partagé" if share is None
                            else f"Propriétés de {share.name}")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(share.name if share else "")
        if share is not None:
            self.name.setToolTip("Renommer le partage ne renomme pas son dossier sur le "
                                 "disque (comportement de QTS).")
        form.addRow("Nom", self.name)
        self.volume = QComboBox()
        if share is None:
            for v in volumes:
                self.volume.addItem(f"{v['alias']} — {v['free']} libres sur {v['capacity']}",
                                    v["id"])
            form.addRow("Volume", self.volume)
            self.path = QLineEdit()
            self.path.setPlaceholderText("Facultatif : dossier existant (/share/…)")
            form.addRow("Chemin", self.path)
        self.comment = QLineEdit(share.comment if share else "")
        form.addRow("Commentaire", self.comment)
        self.guest_before = share.guest_access if share and share.guest_access in GUEST_CHOICES_KEYS \
            else "deny"
        self.guest = QComboBox()
        for value, label in GUEST_CHOICES:
            self.guest.addItem(label, value)
        self.guest.setCurrentIndex(self.guest.findData(self.guest_before))
        form.addRow("Accès invité", self.guest)
        self.hidden = QCheckBox("Masquer le lecteur réseau (invisible dans le voisinage réseau)")
        self.hidden.setChecked(bool(share and not share.browsable))
        form.addRow(self.hidden)
        self.recycle = QCheckBox("Activer la corbeille réseau")
        self.recycle.setChecked(share.recycle if share else True)
        form.addRow(self.recycle)
        self.recycle_admin = QCheckBox("Corbeille réservée aux administrateurs")
        self.recycle_admin.setChecked(bool(share and share.recycle_admin_only))
        form.addRow(self.recycle_admin)
        self.ftp_wo = QCheckBox("Écriture seule en FTP (dépôt sans lecture)")
        self.ftp_wo.setChecked(bool(share and share.ftp_write_only))
        self.ftp_wo.setVisible(share is not None)
        form.addRow(self.ftp_wo)
        self.recycle.toggled.connect(self.recycle_admin.setEnabled)
        self.recycle_admin.setEnabled(self.recycle.isChecked())
        layout.addLayout(form)
        if share is None:
            layout.addWidget(dim_label("Droits initiaux : lecture/écriture pour le groupe "
                                       "administrators ; ajustez-les ensuite avec « Droits… »."))
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Créer" if share is None else "Enregistrer")
        box.button(QDialogButtonBox.Cancel).setText("Annuler")
        box.accepted.connect(self._check)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def _check(self):
        try:
            shares.validate_name(self.name.text())
        except shares.ShareError as e:
            show_error(self, str(e))
            return
        if self.share is None and self.volume.count() == 0:
            show_error(self, "Aucun volume disponible.")
            return
        self.accept()

    def create_args(self) -> dict:
        return dict(name=self.name.text().strip(), volume_id=self.volume.currentData(),
                    comment=self.comment.text().strip(), perms={"@administrators": "W"},
                    recycle=self.recycle.isChecked(),
                    recycle_admin_only=self.recycle_admin.isChecked(),
                    hidden=self.hidden.isChecked(), path=self.path.text().strip(),
                    guest=self.guest.currentData())

    def guest_change(self) -> str:
        """Nouvel accès invité ("" si inchangé)."""
        now = self.guest.currentData()
        return "" if now == self.guest_before else now

    def changed_props(self) -> dict:
        s, props = self.share, {}
        if self.name.text().strip() != s.name:
            props["new_sharename"] = self.name.text().strip()
        if self.comment.text().strip() != s.comment:
            props["comment"] = self.comment.text().strip()
        for key, now, before in (("hidden", self.hidden.isChecked(), not s.browsable),
                                 ("RecycleBinEnable", self.recycle.isChecked(), s.recycle),
                                 ("FTP_writeonly", self.ftp_wo.isChecked(), s.ftp_write_only)):
            if now != before:
                props[key] = int(now)
        if self.recycle.isChecked() and self.recycle_admin.isChecked() != s.recycle_admin_only:
            props["RecycleAdministratorsOnly"] = int(self.recycle_admin.isChecked())
        return props


class PermissionsDialog(QDialog):
    """Droits d'un partage par utilisateur et par groupe (refus > écriture > lecture)."""

    def __init__(self, share: "shares.Share", accounts: "shares.Accounts", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Droits de {share.name}")
        self.setMinimumSize(560, 520)
        layout = QVBoxLayout(self)
        layout.addWidget(dim_label("Un refus l'emporte toujours ; un utilisateur cumule ses "
                                   "droits et ceux de ses groupes. Les privilèges "
                                   "d'application (FTP, File Station…) se règlent dans QTS ▸ "
                                   "Utilisateurs."))
        current = {}
        for principal in share.read:
            current[principal] = "R"
        for principal in share.write:
            current[principal] = "W"
        for principal in share.deny:
            current[principal] = "I"
        principals = ([f"@{g}" for g in sorted(accounts.groups) if g != "guest"]
                      + sorted(accounts.users, key=str.lower))
        principals += [p for p in current if p not in principals and p.lstrip("@") != "guest"]
        self.table = QTableWidget(len(principals), 2)
        setup_table(self.table, ["Utilisateur ou groupe", "Droit"])
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.combos = {}
        for row, principal in enumerate(principals):
            label = f"Groupe {principal[1:]}" if principal.startswith("@") else principal
            self.table.setItem(row, 0, QTableWidgetItem(label))
            combo = QComboBox()
            combo.setAccessibleName(f"Droit de {label}")
            for value, text in PERM_CHOICES:
                combo.addItem(text, value)
            combo.setCurrentIndex(max(0, combo.findData(current.get(principal, ""))))
            self.table.setCellWidget(row, 1, combo)
            self.combos[principal] = combo
        fit_columns(self.table, 260)
        layout.addWidget(self.table)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Appliquer")
        box.button(QDialogButtonBox.Cancel).setText("Annuler")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def wanted(self) -> dict:
        return {p: c.currentData() for p, c in self.combos.items() if c.currentData()}


class SharesPage(BasePage):
    title = "Dossiers partagés"
    subtitle = ("Création, propriétés, droits et suppression des dossiers partagés, par "
                "l'outil officiel de QTS.")

    def build_ui(self):
        self.state: shares.ShareState | None = None
        self.action("Nouveau dossier partagé…", self._create, kind="primary")
        self.icon_action("refresh", "Actualiser", self.refresh)
        self.bar = SelectionBar()
        self.bar.add_button("Droits…", self._permissions)
        self.bar.add_button("Propriétés…", self._edit)
        self.bar.add_button("Ouvrir dans l'explorateur", self._open)
        delete = self.bar.add_button("Supprimer…", self._delete)
        style.set_kind(delete, "danger")
        self.layout_root.addWidget(self.bar)
        self.table = QTableWidget()
        setup_table(self.table, ["Nom", "Chemin", "Commentaire", "Corbeille", "Visible",
                                 "Invités"], status_cols=(3, 4, 5))
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.cellDoubleClicked.connect(lambda *_: self._permissions())
        self.layout_root.addWidget(self.table)

    def refresh(self):
        self.bar.summary.setText("Lecture…")
        run_async(shares.load_state, self._show, self._failed, self.ssh,
                  label="Lecture des dossiers partagés")

    def _failed(self, message):
        self.bar.summary.setText("Lecture impossible")
        show_error(self, message)

    def _show(self, state):
        self.state = state
        rows = sorted(state.shares, key=lambda s: s.name.lower())
        self.table.setRowCount(len(rows))
        for r, s in enumerate(rows):
            name = QTableWidgetItem(s.name)
            name.setData(Qt.UserRole, s.name)
            self.table.setItem(r, 0, name)
            self.table.setItem(r, 1, mono_item(s.path))
            self.table.setItem(r, 2, QTableWidgetItem(s.comment))
            self.table.setItem(r, 3, _yes_no(s.recycle))
            self.table.setItem(r, 4, _yes_no(s.browsable))
            guest = s.guest_access if s.guest_access in GUEST_CHOICES_KEYS else "deny"
            self.table.setItem(r, 5, status_item(dict(GUEST_CHOICES)[guest],
                                                 GUEST_TONE.get(guest, "neutral")))
        fit_columns(self.table, 380)
        self.bar.summary.setText(f"{len(rows)} dossier(s) partagé(s)")
        self._on_selection()

    def selected(self) -> "shares.Share | None":
        row = self.table.currentRow()
        if row < 0 or self.state is None or not self.table.selectedItems():
            return None
        name = self.table.item(row, 0).data(Qt.UserRole)
        return next((s for s in self.state.shares if s.name == name), None)

    def _on_selection(self):
        share = self.selected()
        self.bar.set_selected(share.name if share else None)

    def _run(self, fn, *args, done_text: str, label: str):
        def done(_):
            notify(done_text, "Dossiers partagés", "success")
            self.refresh()
        run_async(fn, done, lambda m: show_error(self, m), self.ssh, *args, label=label,
                  track=True)

    def _create(self):
        def got(volumes):
            dialog = ShareDialog(None, volumes, self)
            try:
                if dialog.exec() != QDialog.Accepted:
                    return
                args = dialog.create_args()
            finally:
                dialog.deleteLater()
            self._run(lambda ssh: shares.create_share(ssh, **args),
                      done_text=f"Dossier partagé « {args['name']} » créé.",
                      label=f"Création du partage {args['name']}")
        run_async(shares.list_volumes, got, lambda m: show_error(self, m), self.ssh,
                  label="Lecture des volumes")

    def _edit(self):
        share = self.selected()
        if share is None:
            return
        dialog = ShareDialog(share, [], self)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            props, guest = dialog.changed_props(), dialog.guest_change()
        finally:
            dialog.deleteLater()

        def save(ssh):
            if guest:           # avant un éventuel renommage : le nom actuel est encore valide
                shares.set_guest_access(ssh, share.name, guest)
            if props:
                shares.set_share_properties(ssh, share.name, **props)
            return True
        if props or guest:
            self._run(save,
                      done_text=f"Propriétés de « {share.name} » enregistrées.",
                      label=f"Propriétés du partage {share.name}")

    def _permissions(self):
        share = self.selected()
        if share is None:
            return
        dialog = PermissionsDialog(share, self.state.accounts, self)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            wanted = dialog.wanted()
        finally:
            dialog.deleteLater()
        self._run(lambda ssh: shares.apply_permissions(ssh, share.name, wanted),
                  done_text=f"Droits de « {share.name} » appliqués.",
                  label=f"Droits du partage {share.name}")

    def _open(self):
        share = self.selected()
        files_page = next((p for p in self.app.pages if p.__class__.__name__ == "FilesPage"),
                          None)
        if share is None or files_page is None:
            return
        self.app.show_page(files_page)
        pane = files_page.active
        if pane.fs is None or pane.fs.kind != "nas":
            files_page.switch_source(pane, "nas")
        pane.navigate(share.path)

    def _delete(self):
        share = self.selected()
        if share is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Supprimer le dossier partagé")
        box.setIcon(QMessageBox.Warning)
        box.setText(f"Supprimer le dossier partagé « {share.name} » ?\n\nSans l'option "
                    f"ci-dessous, seul le partage est retiré : les fichiers restent dans "
                    f"{share.path}.")
        data = QCheckBox("Supprimer aussi toutes les données (irréversible)")
        box.setCheckBox(data)
        ok = box.addButton("Supprimer", QMessageBox.AcceptRole)
        style.set_kind(ok, "danger")
        cancel = box.addButton("Annuler", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not ok:
            return
        delete_data = data.isChecked()
        if delete_data and not confirm(
                self, "Suppression des données",
                f"Toutes les données de {share.path} seront effacées définitivement.",
                "Effacer les données", danger=True):
            return
        self._run(lambda ssh: shares.delete_share(ssh, share.name, delete_data, share.path),
                  done_text=f"Dossier partagé « {share.name} » supprimé.",
                  label=f"Suppression du partage {share.name}")


class AccessPage(BasePage):
    title = "Droits par protocole"
    subtitle = ("Ce que chaque compte peut faire sur chaque dossier partagé, selon le "
                "protocole : SMB, FTP, File Station / Qfile, WebDAV.")

    def build_ui(self):
        self.state: shares.ShareState | None = None
        self.protocol = QComboBox()
        for key, label, _app in shares.PROTOCOLS:
            self.protocol.addItem(label, key)
        self.protocol.setAccessibleName("Protocole")
        self.protocol.currentIndexChanged.connect(lambda _i: self._show())
        self.add_action(self.protocol)
        self.icon_action("refresh", "Actualiser", self.refresh)
        self.services = dim_label("")
        self.layout_root.addWidget(self.services)
        self.table = QTableWidget()
        self.layout_root.addWidget(self.table)
        self.layout_root.addWidget(dim_label(
            "Droit effectif = droit sur le partage (refus > lecture/écriture > lecture "
            "seule), limité par le service et par les privilèges d'application du compte "
            "(QTS ▸ Utilisateurs ▸ Modifier les privilèges d'application). Les "
            "administrateurs ne sont jamais restreints par application. L'écriture seule "
            "FTP est un réglage du partage."))

    def refresh(self):
        run_async(shares.load_state, self._got_state, lambda m: show_error(self, m), self.ssh,
                  label="Lecture des droits")

    def _got_state(self, state):
        self.state = state
        names = {"smb": "SMB", "ftp": "FTP (QuFTP)", "filestation": "File Station",
                 "webdav": "WebDAV"}
        self.services.setText("Services : " + ", ".join(
            f"{names[k]} {'actif' if state.services.get(k) else 'désactivé'}" for k in names))
        self._show()

    def _show(self):
        state = self.state
        if state is None:
            return
        key = self.protocol.currentData()
        users = sorted(state.accounts.users, key=str.lower)
        rows = sorted(state.shares, key=lambda s: s.name.lower())
        setup_table(self.table, ["Dossier partagé"] + users,
                    status_cols=range(1, len(users) + 1))
        self.table.setRowCount(len(rows))
        for r, share in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(share.name))
            for c, user in enumerate(users, 1):
                code = shares.protocol_access(share, user, state.accounts, state.services,
                                              state.privileges)[key]
                self.table.setItem(r, c, status_item(shares.ACCESS_LABEL[code],
                                                     shares.ACCESS_TONE[code]))
        fit_columns(self.table, 200)

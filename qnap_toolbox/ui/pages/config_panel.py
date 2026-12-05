"""Panneau de configuration du serveur : réglages de QTS par l'API officielle QCLI.

Système (date, matériel, ventilation, alimentation, microprogramme), services réseau,
utilisateurs et groupes, journaux, applications livrées avec QTS. Chaque réglage est
décrit dans `qnap/qts.py` ; une boîte unique (`PanelDialog`) les édite tous.
"""

import dataclasses

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ...qnap import qpkg, qts
from ...workers import run_async
from .. import style
from ..widgets import (
    KeyValueList,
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


def _tone(on: bool) -> str:
    return "ok" if on else "neutral"


# ---------------------------------------------------------------------------
# Édition d'un panneau
# ---------------------------------------------------------------------------

class PanelDialog(QDialog):
    """Formulaire d'un panneau : un contrôle par champ, grisé quand son interrupteur est
    éteint, en lecture seule quand l'application ne doit pas y toucher."""

    def __init__(self, panel: qts.Panel, values: dict, parent=None):
        super().__init__(parent)
        self.panel, self.values = panel, values
        self.setWindowTitle(panel.title)
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        if panel.note:
            layout.addWidget(dim_label(panel.note))
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        self.widgets: dict[str, QWidget] = {}
        for f in panel.fields:
            if f.hidden:
                continue                # renvoyé tel que lu (écriture complète)
            w = self._widget(f, values.get(f.key))
            unknown = values.get(f.key) is None
            tip = f.readonly or ("Valeur non fournie par le NAS." if unknown else f.help)
            if tip:
                w.setToolTip(tip)
            if f.readonly or unknown:
                w.setEnabled(False)
            self.widgets[f.key] = w
            if f.kind == "bool":
                form.addRow(w)
            else:
                form.addRow(f.label, w)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Appliquer")
        style.set_kind(buttons.button(QDialogButtonBox.Save), "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._sync()

    def _widget(self, f: qts.Field, value) -> QWidget:
        if f.kind == "bool":
            w = QCheckBox(f.label)
            w.setChecked(bool(value))
            w.toggled.connect(self._sync)
        elif f.kind == "int":
            w = QSpinBox()
            w.setRange(f.lo if f.hi else 0, f.hi or 65535)
            w.setValue(int(value or 0))
            if f.unit:
                w.setSuffix(f" {f.unit}")
        elif f.kind == "choice":
            w = QComboBox()
            for token, label, *_aliases in f.choices:
                w.addItem(label, token)
            index = w.findData(value)
            if index < 0 and value not in ("", None):
                w.addItem(str(value), value)      # valeur inconnue : affichée telle quelle
                index = w.count() - 1
            w.setCurrentIndex(max(index, 0))
            w.currentIndexChanged.connect(self._sync)
        else:
            w = QLineEdit(str(value or ""))
        return w

    def _fixed(self, f: qts.Field) -> bool:
        """Champ que le formulaire ne modifie pas : caché, en lecture seule ou inconnu."""
        return f.hidden or bool(f.readonly) or self.values.get(f.key) is None

    def _sync(self):
        wanted = self.wanted()
        for f in self.panel.fields:
            if not self._fixed(f):
                self.widgets[f.key].setEnabled(self.panel.active(f, wanted))

    def wanted(self) -> dict:
        out = {}
        for f in self.panel.fields:
            if self._fixed(f):
                out[f.key] = self.values.get(f.key)
                continue
            w = self.widgets[f.key]
            if f.kind == "bool":
                out[f.key] = w.isChecked()
            elif f.kind == "int":
                out[f.key] = w.value()
            elif f.kind == "choice":
                out[f.key] = w.currentData()
            else:
                value = w.text().strip()
                if f.key == "excludefile":
                    value = ",".join(x.strip().lstrip(".") for x in value.split(",") if x.strip())
                out[f.key] = value
        return out

    def warnings(self) -> list[str]:
        wanted, out = self.wanted(), []
        for f in self.panel.fields:
            before, after = self.values.get(f.key), wanted.get(f.key)
            if f.kind == "bool" and before != after:
                text = f.warn_on if after else f.warn_off
                if text:
                    out.append(f"{f.label} : {text}")
        return out


def edit_panel(page: BasePage, panel: qts.Panel, values: dict, after):
    """Ouvre le formulaire, confirme les changements sensibles, applique par QCLI."""
    dialog = PanelDialog(panel, values, page)
    try:
        if dialog.exec() != QDialog.Accepted:
            return
        wanted, warnings = dialog.wanted(), dialog.warnings()
    finally:
        dialog.deleteLater()
    try:
        if not qts.changes(panel, values, wanted):
            return
    except qts.QtsError as e:
        show_error(page, str(e))
        return
    if warnings and not confirm(page, panel.title, "\n\n".join(warnings), "Appliquer",
                                danger=True):
        return

    def done(cmds):
        notify(f"{panel.title} : réglage appliqué ({len(cmds)} commande(s) QCLI).",
               "Panneau de configuration", "success")
        after()
    run_async(qts.apply_panel, done, lambda m: show_error(page, m), page.ssh, panel, values,
              wanted, label=f"Réglage : {panel.title}", track=True)


# ---------------------------------------------------------------------------
# Pages de réglages (Système, Services)
# ---------------------------------------------------------------------------

def summary_of(panel: qts.Panel, values: dict) -> tuple[str, str, str]:
    """(état, teinte, détail) d'un panneau pour la liste."""
    main = panel.field(panel.summary) if panel.summary else panel.fields[0]
    value = values.get(main.key)
    state = main.label_of(value)
    if panel.states and main.kind == "bool" and value is not None:
        state = panel.states[0] if value else panel.states[1]
    tone = _tone(bool(value)) if main.kind == "bool" and value is not None else "neutral"
    details = [f"{f.label} : {f.label_of(values.get(f.key))}" for f in panel.fields
               if f is not main and not f.hidden and values.get(f.key) is not None
               and panel.active(f, values)][:3]
    return state, tone, " · ".join(details)


class PanelsPage(BasePage):
    """Liste des panneaux d'un groupe ; double-clic ou « Modifier… » pour les régler."""

    group = ""

    def build_ui(self):
        self.panels = [p for p in qts.PANELS if p.group == self.group]
        self.values: dict = {}
        self.extra_rows: list = []
        self.build_header()
        self.bar = SelectionBar()
        self.bar.add_button("Modifier…", self._edit)
        self.layout_root.addWidget(self.bar)
        self.table = QTableWidget()
        setup_table(self.table, ["Réglage", "État", "Détail"], status_cols=(1,))
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.cellDoubleClicked.connect(lambda *_: self._edit())
        self.layout_root.addWidget(self.table, 1)

    def build_header(self):
        self.icon_action("refresh", "Actualiser", self.refresh)

    def refresh(self):
        self.bar.summary.setText("Lecture…")
        keys = [p.key for p in self.panels]
        run_async(self.load, self._show, self._failed, self.ssh, keys,
                  label=f"Lecture : {self.title}")

    def load(self, ssh, keys):
        return {"panels": qts.read_panels(ssh, keys)}

    def _failed(self, message):
        self.bar.summary.setText("Lecture impossible")
        show_error(self, message)

    def _show(self, data):
        self.values = data["panels"]
        rows = [(p, self.values.get(p.key)) for p in self.panels]
        self.table.setRowCount(len(rows) + len(self.extra_rows))
        for r, (panel, values) in enumerate(rows):
            name = QTableWidgetItem(panel.title)
            name.setData(Qt.UserRole, panel.key)
            self.table.setItem(r, 0, name)
            if isinstance(values, Exception) or values is None:
                self.table.setItem(r, 1, status_item("Illisible", "warn"))
                self.table.setItem(r, 2, QTableWidgetItem(str(values or "")))
                continue
            state, tone, detail = summary_of(panel, values)
            self.table.setItem(r, 1, status_item(state, tone))
            self.table.setItem(r, 2, QTableWidgetItem(detail))
        for i, (label, state, tone, detail) in enumerate(self.extra_rows, start=len(rows)):
            self.table.setItem(i, 0, QTableWidgetItem(label))
            self.table.setItem(i, 1, status_item(state, tone))
            item = QTableWidgetItem(detail)
            item.setForeground(self.palette().placeholderText())
            self.table.setItem(i, 2, item)
        fit_columns(self.table, 300)
        self.bar.summary.setText(f"{len(rows)} réglage(s) · double-clic pour modifier")
        self._on_selection()

    def selected_panel(self) -> qts.Panel | None:
        row = self.table.currentRow()
        if row < 0 or not self.table.selectedItems():
            return None
        key = self.table.item(row, 0).data(Qt.UserRole)
        return qts.PANEL.get(key) if key else None

    def _on_selection(self):
        panel = self.selected_panel()
        self.bar.set_selected(panel.title if panel else None)

    def _edit(self):
        panel = self.selected_panel()
        if panel is None:
            return
        values = self.values.get(panel.key)
        if not isinstance(values, dict):
            show_error(self, f"{panel.title} : lecture impossible, actualisez la page.")
            return
        self.edit(panel, values)

    def edit(self, panel, values):
        edit_panel(self, panel, values, self.refresh)


class SystemConfigPage(PanelsPage):
    title = "Système"
    subtitle = ("Date et heure, matériel, ventilation, alimentation et mises à jour du "
                "microprogramme, réglés par l'outil officiel de QTS.")
    group = "Système"

    def build_header(self):
        self.action("Planification de l'alimentation…", self._schedule)
        self.action("Rechercher une mise à jour", self._check_firmware)
        self.icon_action("refresh", "Actualiser", self.refresh)
        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 14, 12)
        self.facts = KeyValueList([
            ("model", "Modèle"), ("cpu", "Processeur"), ("memory", "Mémoire"),
            ("firmware", "Microprogramme"), ("checked", "Dernière vérification"),
            ("uptime", "En marche depuis")])
        box.addWidget(self.facts)
        self.layout_root.addWidget(card)
        self.timezones: tuple = ()

    def load(self, ssh, keys):
        data = super().load(ssh, keys)
        data["info"] = qts.system_info(ssh)
        if not self.timezones:
            data["timezones"] = qts.timezones(ssh)
        return data

    def _show(self, data):
        self.timezones = data.get("timezones") or self.timezones
        heure = data["panels"].get("heure")
        if self.timezones:
            # fuseaux lus sur le NAS : libellés dans la liste, index dans les commandes
            base = qts.PANEL["heure"]
            tz = dataclasses.replace(base, fields=[
                self._tz_field() if f.key == "timezone" else f for f in base.fields])
            self.panels = [tz if p.key == "heure" else p for p in self.panels]
            if isinstance(heure, dict) and heure.get("timezone") is not None:
                heure["timezone"] = self._tz_field().value(heure["timezone"])
        super()._show(data)
        info = data["info"]
        mem = info.get("total_memory", "")
        try:
            mem = f"{float(mem) / 1024:.0f} Go"
        except ValueError:
            pass
        uptime = " ".join(f"{info[k]} {u}" for k, u in (
            ("system_uptime_day", "j"), ("system_uptime_hour", "h"), ("system_uptime_min", "min"))
            if info.get(k) not in (None, "", "0"))
        self.facts.set("model", info.get("model_name") or info.get("Model"))
        self.facts.set("cpu", info.get("CPU"))
        self.facts.set("memory", mem)
        self.facts.set("firmware", f"QTS {info.get('firmware_version', '')} "
                                   f"(build {info.get('firmware_build_time', '')})")
        self.facts.set("checked", info.get("Last_checked"))
        self.facts.set("uptime", uptime)

    def _tz_field(self) -> qts.Field:
        return dataclasses.replace(qts.PANEL["heure"].field("timezone"), choices=self.timezones)

    def edit(self, panel, values):
        panel = next((p for p in self.panels if p.key == panel.key), panel)
        edit_panel(self, panel, values, self.refresh)

    def _check_firmware(self):
        def done(info):
            states = {k: v for k, v in info.items() if k in (
                "Official", "Recommended", "Important_Security", "Beta")}
            news = [k for k, v in states.items() if "new version" in v.lower()]
            if news and news != ["Beta"]:
                notify("Une mise à jour de QTS est disponible : installez-la depuis QTS "
                       "(Panneau de configuration ▸ Mise à jour du microprogramme).",
                       "Microprogramme", "info")
            else:
                beta = " (une bêta existe)" if "Beta" in news else ""
                notify(f"QTS {info.get('Version', '')} est à jour{beta}.", "Microprogramme",
                       "success")
        run_async(qts.check_firmware, done, lambda m: show_error(self, m), self.ssh,
                  label="Recherche d'une mise à jour de QTS", track=True)

    def _schedule(self):
        dialog = ScheduleDialog(self)
        dialog.exec()
        dialog.deleteLater()


class ServicesConfigPage(PanelsPage):
    title = "Services"
    subtitle = ("Partage Windows et Apple, NFS, FTP, Telnet et SSH, serveur de temps et "
                "corbeille réseau.")
    group = "Services"

    def build_header(self):
        empty = self.action("Vider la corbeille réseau…", self._empty_bins)
        style.set_kind(empty, "danger")
        self.icon_action("refresh", "Actualiser", self.refresh)

    def load(self, ssh, keys):
        data = super().load(ssh, keys)
        data["cfg"] = qts.cfg_services(ssh)
        return data

    def _show(self, data):
        self.extra_rows = [(label, "Activé" if on else "Désactivé", _tone(on), "Réglable dans QTS")
                           for label, on in data.get("cfg", [])]
        super()._show(data)

    def _empty_bins(self):
        if not confirm(self, "Vider la corbeille réseau",
                       "Tous les fichiers des corbeilles @Recycle de tous les dossiers partagés "
                       "seront définitivement effacés. Cette action est irréversible.",
                       "Vider", danger=True):
            return
        run_async(qts.empty_recycle_bins,
                  lambda _: notify("Corbeille réseau vidée.", "Services", "success"),
                  lambda m: show_error(self, m), self.ssh,
                  label="Vidage de la corbeille réseau", track=True)


class ScheduleDialog(QDialog):
    """Planification de l'alimentation : liste, ajout, retrait (appliqués aussitôt)."""

    def __init__(self, page: BasePage):
        super().__init__(page)
        self.page = page
        self.setWindowTitle("Planification de l'alimentation")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.addWidget(dim_label("Arrêts, redémarrages et mises en marche automatiques. "
                                   "Activez la planification dans le réglage Alimentation."))
        self.table = QTableWidget()
        setup_table(self.table, ["N°", "Action", "Quand", "Heure"])
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        layout.addWidget(self.table)
        row = QHBoxLayout()
        self.action = QComboBox()
        for key, label in qts.SCHEDULE_ACTIONS.items():
            self.action.addItem(label, key)
        self.day = QComboBox()
        for key, label in qts.SCHEDULE_DAYS.items():
            self.day.addItem(label, key)
        self.time = QTimeEdit(QTime(23, 0))
        self.time.setDisplayFormat("HH:mm")
        add = QPushButton("Ajouter")
        add.clicked.connect(self._add)
        remove = QPushButton("Retirer")
        remove.clicked.connect(self._remove)
        for w in (self.action, self.day, self.time, add, remove):
            row.addWidget(w)
        layout.addLayout(row)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self._reload()

    def _reload(self):
        run_async(qts.power_schedule, self._show, lambda m: show_error(self, m),
                  self.page.ssh, label="Lecture de la planification")

    def _show(self, rows):
        self.table.setRowCount(len(rows))
        for r, entry in enumerate(rows):
            action = qts._schedule_word(entry.get("ActionType", ""), qts.SCHEDULE_ACTIONS)
            day = qts._schedule_word(entry.get("DaySchedule", ""), qts.SCHEDULE_DAYS)
            values = [entry.get("ActionNumber", ""), qts.SCHEDULE_ACTIONS.get(action, action),
                      qts.SCHEDULE_DAYS.get(day, day),
                      f"{int(entry.get('Hour') or 0):02d}:{int(entry.get('Min') or 0):02d}"]
            for c, v in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(v))
        fit_columns(self.table)

    def _add(self):
        t = self.time.time()
        run_async(qts.add_power_action, lambda _: self._reload(),
                  lambda m: show_error(self, m), self.page.ssh, self.action.currentData(),
                  self.day.currentData(), t.hour(), t.minute(),
                  label="Ajout d'une action planifiée", track=True)

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedItems()})
        numbers = [self.table.item(r, 0).text() for r in rows]
        if numbers:
            run_async(qts.remove_power_actions, lambda _: self._reload(),
                      lambda m: show_error(self, m), self.page.ssh, numbers,
                      label="Retrait d'actions planifiées", track=True)


# ---------------------------------------------------------------------------
# Utilisateurs et groupes
# ---------------------------------------------------------------------------

class CheckListDialog(QDialog):
    """Liste à cocher (groupes d'un compte, membres d'un groupe, droits d'application)."""

    def __init__(self, title: str, text: str, items: list[tuple[str, str]], checked: set,
                 parent=None, locked: set = frozenset()):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        layout.addWidget(dim_label(text))
        self.list = QListWidget()
        for key, label in items:
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            if key in locked:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            item.setCheckState(Qt.Checked if key in checked else Qt.Unchecked)
            self.list.addItem(item)
        layout.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Appliquer")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def checked(self) -> set:
        return {self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked}


def ask_checks(parent, title, text, items, checked, locked=frozenset()) -> set | None:
    dialog = CheckListDialog(title, text, items, checked, parent, locked)
    try:
        return dialog.checked() if dialog.exec() == QDialog.Accepted else None
    finally:
        dialog.deleteLater()


class UserDialog(QDialog):
    """Nouveau compte, ou nouveau mot de passe (`name` fourni)."""

    def __init__(self, groups: list[str], parent=None, name: str = ""):
        super().__init__(parent)
        self.setWindowTitle(f"Mot de passe de {name}" if name else "Nouvel utilisateur")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(name)
        self.name.setReadOnly(bool(name))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setMaxLength(qts.PASSWORD_MAX)
        self.again = QLineEdit()
        self.again.setEchoMode(QLineEdit.Password)
        self.again.setMaxLength(qts.PASSWORD_MAX)
        self.description = QLineEdit()
        self.email = QLineEdit()
        form.addRow("Nom du compte", self.name)
        form.addRow("Mot de passe", self.password)
        form.addRow("Confirmation", self.again)
        self.groups = None
        if not name:
            form.addRow("Description", self.description)
            form.addRow("Courriel", self.email)
            self.groups = QListWidget()
            for g in groups:
                item = QListWidgetItem(g)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                self.groups.addItem(item)
            self.groups.setMaximumHeight(120)
            form.addRow("Groupes", self.groups)
        layout.addLayout(form)
        layout.addWidget(dim_label(f"{qts.PASSWORD_MAX} caractères au plus (limite de QCLI). "
                                   "Le mot de passe passe par l'entrée standard : il "
                                   "n'apparaît ni dans les commandes ni dans le journal."))
        self.error = QLabel("")
        style.set_tone(self.error, "error")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Créer" if not name else "Changer")
        style.set_kind(buttons.button(QDialogButtonBox.Ok), "primary")
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _check(self):
        if not self.name.text().strip():
            self.error.setText("Indiquez un nom de compte.")
        elif not self.password.text():
            self.error.setText("Indiquez un mot de passe.")
        elif self.password.text() != self.again.text():
            self.error.setText("Les deux mots de passe diffèrent.")
        else:
            self.accept()

    def selected_groups(self) -> list[str]:
        if self.groups is None:
            return []
        return [self.groups.item(i).text() for i in range(self.groups.count())
                if self.groups.item(i).checkState() == Qt.Checked]


class AccountsPage(BasePage):
    """Base des pages Utilisateurs et Groupes : lecture commune des comptes."""

    def build_ui(self):
        self.data = {"users": [], "groups": []}
        self.build_header()
        self.bar = SelectionBar()
        self.build_bar()
        self.layout_root.addWidget(self.bar)
        self.table = QTableWidget()
        self.build_table()
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.layout_root.addWidget(self.table, 1)

    def refresh(self):
        self.bar.summary.setText("Lecture…")
        run_async(qts.list_users, self._got, self._failed, self.ssh,
                  label="Lecture des comptes")

    def _failed(self, message):
        self.bar.summary.setText("Lecture impossible")
        show_error(self, message)

    def _got(self, data):
        self.data = data
        self.show_rows()
        self._on_selection()

    def selected_key(self) -> str | None:
        row = self.table.currentRow()
        if row < 0 or not self.table.selectedItems():
            return None
        return self.table.item(row, 0).data(Qt.UserRole)

    def _on_selection(self):
        self.bar.set_selected(self.selected_key())

    def run(self, fn, *args, done: str):
        def ok(_):
            notify(done, self.title, "success")
            self.refresh()
        run_async(fn, ok, lambda m: show_error(self, m), self.ssh, *args, label=done,
                  track=True)

    @property
    def me(self) -> str:
        return getattr(self.ssh, "username", "")


class UsersPage(AccountsPage):
    title = "Utilisateurs"
    subtitle = ("Comptes locaux du NAS : création, mot de passe, groupes, applications "
                "autorisées, activation et suppression.")

    def build_header(self):
        self.action("Nouvel utilisateur…", self._create, kind="primary")
        self.action("Quota…", self._quota)
        self.icon_action("refresh", "Actualiser", self.refresh)

    def build_bar(self):
        self.bar.add_button("Mot de passe…", self._password)
        self.bar.add_button("Groupes…", self._groups)
        self.bar.add_button("Applications…", self._apps)
        self.toggle_btn = self.bar.add_button("Désactiver", self._toggle)
        self.delete_btn = self.bar.add_button("Supprimer…", self._delete)
        style.set_kind(self.delete_btn, "danger")

    def build_table(self):
        setup_table(self.table, ["Compte", "Nom complet", "État", "Groupes", "Description"],
                    status_cols=(2,))
        self.table.cellDoubleClicked.connect(lambda *_: self._groups())

    def show_rows(self):
        users = self.data["users"]
        self.table.setRowCount(len(users))
        for r, u in enumerate(users):
            name = QTableWidgetItem(u["username"])
            name.setData(Qt.UserRole, u["username"])
            self.table.setItem(r, 0, name)
            self.table.setItem(r, 1, QTableWidgetItem(u.get("fullName", "")))
            admin = "administrators" in u["groups"]
            state = ("Administrateur" if admin else "Actif") if u["enabled"] else "Désactivé"
            tone = ("warn" if admin else "ok") if u["enabled"] else "neutral"
            self.table.setItem(r, 2, status_item(state, tone))
            self.table.setItem(r, 3, QTableWidgetItem(", ".join(
                g for g in u["groups"] if g != "everyone")))
            self.table.setItem(r, 4, QTableWidgetItem(u.get("description", "")))
        fit_columns(self.table, 320)
        self.bar.summary.setText(f"{len(users)} compte(s)"
                                 + (" · dossiers personnels activés" if self.data.get("home")
                                    else ""))

    def user(self) -> dict | None:
        key = self.selected_key()
        return next((u for u in self.data["users"] if u["username"] == key), None)

    def _on_selection(self):
        super()._on_selection()
        u = self.user()
        if u:
            self.toggle_btn.setText("Désactiver" if u["enabled"] else "Activer")
            protected = u["username"] in qts.PROTECTED_USERS or u["username"] == self.me
            self.toggle_btn.setEnabled(not (protected and u["enabled"]))
            self.delete_btn.setEnabled(not protected)

    def _create(self):
        dialog = UserDialog([g["groupname"] for g in self.data["groups"]
                             if g["groupname"] != "everyone"], self)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            name, password = dialog.name.text().strip(), dialog.password.text()
            args = (dialog.description.text().strip(), dialog.selected_groups(),
                    dialog.email.text().strip())
        finally:
            dialog.deleteLater()
        self.run(qts.add_user, name, password, *args, done=f"Compte « {name} » créé.")

    def _password(self):
        u = self.user()
        if u is None:
            return
        if u["username"] == "admin":
            show_error(self, "Le mot de passe du compte admin se change dans QTS (il exige "
                             "l'ancien mot de passe).")
            return
        dialog = UserDialog([], self, u["username"])
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            password = dialog.password.text()
        finally:
            dialog.deleteLater()
        self.run(qts.set_password, u["username"], password,
                 done=f"Mot de passe de « {u['username']} » changé.")

    def _groups(self):
        u = self.user()
        if u is None:
            return
        groups = [g["groupname"] for g in self.data["groups"]]
        locked = {"everyone"} | ({"administrators"} if u["username"] in ("admin", self.me)
                                 else set())
        wanted = ask_checks(self, f"Groupes de {u['username']}",
                            "Les droits d'un groupe s'ajoutent à ceux du compte. Le groupe "
                            "administrators donne tous les droits sur le NAS.",
                            [(g, g) for g in groups], set(u["groups"]), locked)
        if wanted is None:
            return
        add, remove = sorted(wanted - set(u["groups"])), sorted(set(u["groups"]) - wanted)
        if "administrators" in add and not confirm(
                self, "Groupe administrators",
                f"« {u['username']} » aura tous les droits sur le NAS (réglages, SSH, "
                "données de tous les partages).", "Ajouter", danger=True):
            return
        if add or remove:
            self.run(qts.set_user_groups, u["username"], add, remove,
                     done=f"Groupes de « {u['username']} » modifiés.")

    def _apps(self):
        u = self.user()
        if u is None:
            return

        def got(current):
            wanted = ask_checks(
                self, f"Applications de {u['username']}",
                "Protocoles et applications que ce compte peut utiliser (privilèges "
                "d'application de QTS). Les administrateurs ne sont jamais restreints.",
                [(k, label) for k, label in qts.APP_PRIVILEGES if k in current],
                {k for k, v in current.items() if v})
            if wanted is not None:
                values = {k: k in wanted for k in current}
                self.run(qts.set_app_privileges, u["username"], values, current,
                         done=f"Applications de « {u['username']} » modifiées.")
        run_async(qts.user_privileges, got, lambda m: show_error(self, m), self.ssh,
                  u["username"], label="Lecture des privilèges d'application")

    def _toggle(self):
        u = self.user()
        if u is None:
            return
        enable = not u["enabled"]
        if not enable and not confirm(self, "Désactiver le compte",
                                      f"« {u['username']} » ne pourra plus se connecter (SMB, "
                                      "FTP, QTS…). Ses données sont conservées.", "Désactiver"):
            return
        self.run(lambda ssh: qts.edit_user(ssh, u["username"], enabled=enable),
                 done=f"Compte « {u['username']} » {'activé' if enable else 'désactivé'}.")

    def _delete(self):
        u = self.user()
        if u is None:
            return
        if u["username"] in qts.PROTECTED_USERS or u["username"] == self.me:
            show_error(self, "Ce compte ne peut pas être supprimé ici.")
            return
        box = confirm(self, "Supprimer le compte",
                      f"Le compte « {u['username']} » sera supprimé. Son dossier personnel "
                      "est conservé.", "Supprimer", danger=True)
        if box:
            self.run(qts.delete_users, [u["username"]], False,
                     done=f"Compte « {u['username']} » supprimé.")

    def _quota(self):
        panel = qts.PANEL["quota"]
        run_async(lambda ssh: qts.read_panels(ssh, [panel.key])[panel.key],
                  lambda values: edit_panel(self, panel, values, self.refresh)
                  if isinstance(values, dict) else show_error(self, str(values)),
                  lambda m: show_error(self, m), self.ssh, label="Lecture du quota")


class GroupsPage(AccountsPage):
    title = "Groupes"
    subtitle = ("Groupes d'utilisateurs : création, membres et suppression. administrators "
                "et everyone sont des groupes système.")

    def build_header(self):
        self.action("Nouveau groupe…", self._create, kind="primary")
        self.icon_action("refresh", "Actualiser", self.refresh)

    def build_bar(self):
        self.bar.add_button("Membres…", self._members)
        delete = self.bar.add_button("Supprimer…", self._delete)
        style.set_kind(delete, "danger")

    def build_table(self):
        setup_table(self.table, ["Groupe", "Membres", "Description"])
        self.table.cellDoubleClicked.connect(lambda *_: self._members())

    def show_rows(self):
        groups = self.data["groups"]
        self.table.setRowCount(len(groups))
        for r, g in enumerate(groups):
            name = QTableWidgetItem(g["groupname"])
            name.setData(Qt.UserRole, g["groupname"])
            self.table.setItem(r, 0, name)
            members = g["members"]
            text = ", ".join(members[:6]) + (f" (+{len(members) - 6})" if len(members) > 6 else "")
            self.table.setItem(r, 1, QTableWidgetItem(text or "—"))
            self.table.setItem(r, 2, QTableWidgetItem(g.get("description", "")))
        fit_columns(self.table, 360)
        self.bar.summary.setText(f"{len(groups)} groupe(s)")

    def group(self) -> dict | None:
        key = self.selected_key()
        return next((g for g in self.data["groups"] if g["groupname"] == key), None)

    def _create(self):
        name = ask_text(self, "Nouveau groupe", "Nom du groupe (lettres, chiffres, tirets) :")
        if not name:
            return
        users = [u["username"] for u in self.data["users"]]
        members = ask_checks(self, f"Membres de {name}", "Comptes à placer dans le groupe :",
                             [(u, u) for u in users], set())
        if members is not None:
            self.run(qts.add_group, name, sorted(members), done=f"Groupe « {name} » créé.")

    def _members(self):
        g = self.group()
        if g is None:
            return
        if g["groupname"] == "everyone":
            show_error(self, "Le groupe everyone contient toujours tous les comptes locaux.")
            return
        users = [u["username"] for u in self.data["users"]]
        locked = {"admin", self.me} if g["groupname"] == "administrators" else set()
        wanted = ask_checks(self, f"Membres de {g['groupname']}", "Comptes membres du groupe :",
                            [(u, u) for u in users], set(g["members"]), locked)
        if wanted is None:
            return
        add, remove = sorted(wanted - set(g["members"])), sorted(set(g["members"]) - wanted)
        if g["groupname"] == "administrators" and add and not confirm(
                self, "Groupe administrators",
                f"{', '.join(add)} aura (auront) tous les droits sur le NAS.", "Ajouter",
                danger=True):
            return
        if add or remove:
            self.run(qts.set_group_members, g["groupname"], add, remove,
                     done=f"Membres de « {g['groupname']} » modifiés.")

    def _delete(self):
        g = self.group()
        if g is None:
            return
        if g["groupname"] in qts.PROTECTED_GROUPS:
            show_error(self, "Les groupes administrators et everyone ne se suppriment pas.")
            return
        if confirm(self, "Supprimer le groupe",
                   f"Le groupe « {g['groupname']} » sera supprimé ; ses membres perdent les "
                   "droits qu'il leur donnait.", "Supprimer", danger=True):
            self.run(qts.delete_groups, [g["groupname"]],
                     done=f"Groupe « {g['groupname']} » supprimé.")


def ask_text(parent, title: str, label: str, text: str = "") -> str:
    from PySide6.QtWidgets import QInputDialog
    value, ok = QInputDialog.getText(parent, title, label, text=text)
    return value.strip() if ok else ""


# ---------------------------------------------------------------------------
# Journaux
# ---------------------------------------------------------------------------

LOG_VIEWS = [("events", "Événements système"), ("connections", "Connexions"),
             ("online", "Utilisateurs connectés")]
LOG_TONE = {"info": "neutral", "warning": "warn", "warn": "warn", "error": "error"}


class LogsPage(BasePage):
    title = "Journaux"
    subtitle = ("Événements système, connexions et utilisateurs connectés, lus dans QuLog "
                "Center.")

    def build_ui(self):
        self.rows: list = []
        self.total = 0
        self.action("Réglages du journal…", self._settings)
        self.icon_action("refresh", "Actualiser", self.refresh)
        bar = QHBoxLayout()
        self.view = QComboBox()
        for key, label in LOG_VIEWS:
            self.view.addItem(label, key)
        self.kind = QComboBox()
        for key, label in qts.LOG_TYPES.items():
            self.kind.addItem(label, key)
        self.count = QSpinBox()
        self.count.setRange(50, 5000)
        self.count.setSingleStep(50)
        self.count.setValue(300)
        self.count.setPrefix("Dernières ")
        self.count.setSuffix(" entrées")
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrer (compte, adresse, texte)…")
        self.filter.setClearButtonEnabled(True)
        for w in (self.view, self.kind, self.count):
            bar.addWidget(w)
        bar.addWidget(self.filter, 1)
        self.layout_root.addLayout(bar)
        self.summary = dim_label("", wrap=False)
        self.layout_root.addWidget(self.summary)
        self.table = QTableWidget()
        setup_table(self.table, [], status_cols=(0,))
        self.layout_root.addWidget(self.table, 1)
        self.view.currentIndexChanged.connect(self.refresh)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.count.editingFinished.connect(self.refresh)
        self.filter.textChanged.connect(self._populate)

    def refresh(self):
        view = self.view.currentData()
        self.kind.setEnabled(view != "online")
        self.count.setEnabled(view != "online")
        self.summary.setText("Lecture…")

        def load(ssh):
            if view == "online":
                rows = qts.online_users(ssh)
                return rows, len(rows)
            return qts.event_log(ssh, self.kind.currentData(), self.count.value(),
                                 connections=view == "connections")
        run_async(load, self._show, self._failed, self.ssh, label="Lecture des journaux")

    def _failed(self, message):
        self.summary.setText("Lecture impossible")
        show_error(self, message)

    def _show(self, result):
        self.rows, self.total = result
        self._populate()

    def _populate(self):
        view = self.view.currentData()
        if view == "online":
            cols = [("date", "Date"), ("time", "Heure"), ("user", "Compte"), ("ip", "Adresse"),
                    ("computer", "Ordinateur"), ("connection_type", "Protocole"),
                    ("accessed_resources", "Ressource")]
        else:
            cols = [("type", "Type"), ("date", "Date"), ("time", "Heure"), ("user", "Compte"),
                    ("ip", "Adresse")]
            cols += ([("connection_type", "Protocole"), ("accessed_resources", "Ressource"),
                      ("action", "Action")] if view == "connections" else [("desc", "Événement")])
        needle = self.filter.text().strip().lower()
        rows = [r for r in self.rows
                if not needle or needle in " ".join(r.values()).lower()]
        self.table.clear()
        setup_table(self.table, [label for _k, label in cols],
                    status_cols=(0,) if view != "online" else ())
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, (key, _label) in enumerate(cols):
                value = row.get(key, "")
                if key == "type":
                    item = status_item({"info": "Info", "warning": "Avertissement",
                                        "error": "Erreur"}.get(value.lower(), value),
                                       LOG_TONE.get(value.lower(), "neutral"))
                elif key == "ip":
                    item = mono_item(value)
                else:
                    item = QTableWidgetItem(value)
                    if key in ("desc", "action"):
                        item.setToolTip(value)
                self.table.setItem(r, c, item)
        fit_columns(self.table, 260)
        shown = f"{len(rows)} affichée(s)"
        self.summary.setText(f"{shown} sur {self.total} entrée(s)" if view != "online"
                             else f"{len(rows)} connexion(s) ouverte(s)")

    def _settings(self):
        panel = qts.PANEL["journal"]
        run_async(lambda ssh: qts.read_panels(ssh, [panel.key])[panel.key],
                  lambda values: edit_panel(self, panel, values, lambda: None)
                  if isinstance(values, dict) else show_error(self, str(values)),
                  lambda m: show_error(self, m), self.ssh, label="Lecture des réglages du journal")


# ---------------------------------------------------------------------------
# Applications livrées avec QTS
# ---------------------------------------------------------------------------

class QtsAppsPage(BasePage):
    title = "Applications QTS"
    subtitle = ("Les applications installées d'office avec QTS : leur rôle et ce que leur "
                "arrêt interrompt.")

    def build_ui(self):
        self.apps: list = []
        self.icon_action("refresh", "Actualiser", self.refresh)
        self.bar = SelectionBar()
        self.start_btn = self.bar.add_button("Démarrer", lambda: self._action("start"))
        self.stop_btn = self.bar.add_button("Arrêter…", lambda: self._action("stop"))
        self.layout_root.addWidget(self.bar)
        self.table = QTableWidget()
        setup_table(self.table, ["Application", "État", "Rôle", "Son arrêt interrompt",
                                 "Version"], status_cols=(1,))
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.layout_root.addWidget(self.table, 1)
        self.layout_root.addWidget(dim_label(
            "Les autres applications (App Center) se gèrent dans Applications ▸ Installées."))

    def refresh(self):
        self.bar.summary.setText("Lecture…")
        run_async(qpkg.list_qpkgs, self._show, self._failed, self.ssh,
                  label="Lecture des applications QTS")

    def _failed(self, message):
        self.bar.summary.setText("Lecture impossible")
        show_error(self, message)

    def _show(self, apps):
        self.apps = [a for a in apps if a["name"] in qts.SYSTEM_APPS]
        self.table.setRowCount(len(self.apps))
        for r, app in enumerate(self.apps):
            role, cuts = qts.SYSTEM_APPS[app["name"]]
            name = QTableWidgetItem(app["display_name"])
            name.setData(Qt.UserRole, app["name"])
            self.table.setItem(r, 0, name)
            self.table.setItem(r, 1, status_item("En marche" if app["enabled"] else "Arrêtée",
                                                 _tone(app["enabled"])))
            self.table.setItem(r, 2, QTableWidgetItem(role))
            self.table.setItem(r, 3, QTableWidgetItem(cuts or "—"))
            self.table.setItem(r, 4, mono_item(app["version"]))
        fit_columns(self.table, 360)
        running = sum(a["enabled"] for a in self.apps)
        self.bar.summary.setText(f"{len(self.apps)} application(s) QTS · {running} en marche")
        self._on_selection()

    def selected(self) -> dict | None:
        row = self.table.currentRow()
        if row < 0 or not self.table.selectedItems():
            return None
        key = self.table.item(row, 0).data(Qt.UserRole)
        return next((a for a in self.apps if a["name"] == key), None)

    def _on_selection(self):
        app = self.selected()
        self.bar.set_selected(app["display_name"] if app else None)
        if app:
            self.start_btn.setEnabled(not app["enabled"])
            self.stop_btn.setEnabled(app["enabled"])

    def _action(self, action: str):
        app = self.selected()
        if app is None:
            return
        cuts = qts.SYSTEM_APPS[app["name"]][1]
        if action == "stop" and not confirm(
                self, f"Arrêter {app['display_name']}",
                (f"L'arrêt interrompt {cuts}. " if cuts else "")
                + "L'application reste installée et peut être redémarrée ici.",
                "Arrêter", danger=bool(cuts)):
            return
        verb = "démarrée" if action == "start" else "arrêtée"

        def done(_):
            notify(f"{app['display_name']} {verb}.", self.title, "success")
            self.refresh()
        run_async(qpkg.qpkg_action, done, lambda m: show_error(self, m), self.ssh, app, action,
                  label=f"{app['display_name']} : {action}", track=True)
